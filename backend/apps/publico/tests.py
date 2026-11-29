import pathlib
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.agenda.disponibilidade import dias_de_atendimento, horarios_livres
from apps.agenda.models import Agendamento
from apps.cadastros.models import Barbeiro, Bloqueio, Cliente, HorarioTrabalho, Servico
from apps.contas.models import Barbearia

SP = ZoneInfo('America/Sao_Paulo')
# Uma quinta-feira fixa (weekday 3), para os testes não dependerem do dia de hoje.
QUINTA = date(2026, 10, 1)
AGORA = datetime(2026, 9, 30, 12, 0, tzinfo=SP)


def proxima_quinta():
    """A quinta-feira da semana que vem: sempre no futuro e dentro dos 30 dias."""
    hoje = timezone.localdate()
    return hoje + timedelta(days=(3 - hoje.weekday()) % 7 + 7)


def em(dia, hora, minuto=0):
    return datetime.combine(dia, time(hora, minuto), tzinfo=SP)


class Base(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.barbearia = Barbearia.objects.create(nome='Barbearia do João', telefone='(11) 93456-7890')
        cls.ricardo = Barbeiro.objects.create(barbearia=cls.barbearia, nome='Ricardo')
        cls.corte = Servico.objects.create(barbearia=cls.barbearia, nome='Corte', preco=Decimal('40'), duracao_minutos=30)
        # Quinta: 09:00-12:00 e 13:00-15:00 (almoço 12-13).
        HorarioTrabalho.objects.create(barbeiro=cls.ricardo, dia_semana=3, inicio=time(9), fim=time(12))
        HorarioTrabalho.objects.create(barbeiro=cls.ricardo, dia_semana=3, inicio=time(13), fim=time(15))

    def livres(self, dia=QUINTA, agora=AGORA):
        return [h.astimezone(SP).strftime('%H:%M') for h in horarios_livres(self.ricardo, self.corte, dia, agora)]


class DisponibilidadeTests(Base):
    def test_horarios_dentro_do_expediente_e_fora_do_almoco(self):
        livres = self.livres()
        self.assertEqual(livres[0], '09:00')
        self.assertIn('11:30', livres)  # 11:30-12:00 cabe
        self.assertNotIn('11:45', livres)  # 11:45-12:15 invadiria o almoço
        self.assertNotIn('12:00', livres)
        self.assertIn('13:00', livres)
        self.assertEqual(livres[-1], '14:30')

    def test_agendamento_existente_ocupa_o_horario(self):
        Agendamento.objects.create(
            barbearia=self.barbearia, cliente=Cliente.objects.create(barbearia=self.barbearia, nome='A'),
            barbeiro=self.ricardo, servico=self.corte, inicio=em(QUINTA, 10),
        )
        livres = self.livres()
        self.assertNotIn('09:45', livres)  # 09:45-10:15 bateria nas 10:00
        self.assertNotIn('10:00', livres)
        self.assertNotIn('10:15', livres)
        self.assertIn('09:30', livres)
        self.assertIn('10:30', livres)

    def test_cancelado_nao_ocupa(self):
        Agendamento.objects.create(
            barbearia=self.barbearia, cliente=Cliente.objects.create(barbearia=self.barbearia, nome='A'),
            barbeiro=self.ricardo, servico=self.corte, inicio=em(QUINTA, 10), status='cancelado',
        )
        self.assertIn('10:00', self.livres())

    def test_folga_zera_o_dia(self):
        Bloqueio.objects.create(barbeiro=self.ricardo, data_inicio=QUINTA, data_fim=QUINTA)
        self.assertEqual(self.livres(), [])
        self.assertNotIn(QUINTA, dias_de_atendimento(self.ricardo, a_partir_de=QUINTA - timedelta(days=1)))

    def test_antecedencia_minima_de_uma_hora(self):
        livres = self.livres(agora=em(QUINTA, 9, 50))
        self.assertNotIn('10:30', livres)
        self.assertEqual(livres[0], '11:00')

    def test_dia_sem_turno(self):
        self.assertEqual(self.livres(dia=QUINTA + timedelta(days=1)), [])


class AgendamentoPeloClienteTests(Base):
    # Aqui o relógio é o real: o agendamento é feito na próxima quinta.
    def setUp(self):
        self.quinta = proxima_quinta()
    def url(self, **params):
        base = reverse('publico:agendar', args=[self.barbearia.slug])
        return base + ('?' + '&'.join(f'{k}={v}' for k, v in params.items()) if params else '')

    def dados(self, **extra):
        dados = {
            'servico': self.corte.pk, 'barbeiro': self.ricardo.pk, 'data': self.quinta.isoformat(), 'hora': '10:00',
            'nome': 'Maria Clara', 'telefone': '(11) 91234-5678',
        }
        dados.update(extra)
        return dados

    def test_endereco_gerado_pelo_nome(self):
        self.assertEqual(self.barbearia.slug, 'barbearia-do-joao')

    def test_passos_aparecem_conforme_as_escolhas(self):
        self.assertContains(self.client.get(self.url()), 'Ricardo')
        self.assertContains(self.client.get(self.url(barbeiro=self.ricardo.pk)), 'Corte')
        resposta = self.client.get(self.url(servico=self.corte.pk, barbeiro=self.ricardo.pk, data=self.quinta.isoformat()))
        self.assertContains(resposta, '09:00')
        self.assertContains(resposta, '14:30')

    def test_agendar_cria_cliente_e_agendamento(self):
        resposta = self.client.post(self.url(), self.dados())
        self.assertEqual(resposta.status_code, 302)
        ag = Agendamento.objects.get()
        self.assertEqual((ag.cliente.nome, ag.inicio, ag.status), ('Maria Clara', em(self.quinta, 10), 'agendado'))
        confirmacao = self.client.get(resposta['Location'])
        self.assertContains(confirmacao, 'Horário confirmado')
        self.assertContains(confirmacao, 'wa.me/5511934567890')

    def test_cliente_existente_e_reconhecido_pelo_telefone(self):
        existente = Cliente.objects.create(barbearia=self.barbearia, nome='Maria C. Souza', telefone='11912345678')
        self.client.post(self.url(), self.dados(telefone='+55 (11) 91234-5678', nome='Maria'))
        self.assertEqual(Agendamento.objects.get().cliente, existente)
        self.assertEqual(Cliente.objects.count(), 1)

    def test_horario_ocupado_nao_agenda(self):
        self.client.post(self.url(), self.dados())
        resposta = self.client.post(self.url(), self.dados(nome='Outra Pessoa', telefone='(11) 95555-4444'))
        self.assertContains(resposta, 'não está mais disponível')
        self.assertEqual(Agendamento.objects.count(), 1)

    def test_horario_fora_do_expediente_nao_agenda(self):
        self.client.post(self.url(), self.dados(hora='12:15'))
        self.assertFalse(Agendamento.objects.exists())

    def test_telefone_invalido(self):
        resposta = self.client.post(self.url(), self.dados(telefone='1234'))
        self.assertContains(resposta, 'Confira o número')
        self.assertFalse(Agendamento.objects.exists())

    def test_limite_de_horarios_por_telefone(self):
        for hora in ('09:00', '09:30', '10:00'):
            self.client.post(self.url(), self.dados(hora=hora))
        resposta = self.client.post(self.url(), self.dados(hora='11:00'))
        self.assertContains(resposta, 'já tem 3 horários marcados')
        self.assertEqual(Agendamento.objects.count(), 3)

    def test_robo_e_ignorado(self):
        self.client.post(self.url(), self.dados(site='http://spam'))
        self.assertFalse(Agendamento.objects.exists())

    def test_agendamento_online_desligado(self):
        Barbearia.objects.filter(pk=self.barbearia.pk).update(agendamento_online=False)
        self.assertEqual(self.client.get(self.url()).status_code, 404)

    def test_confirmacao_com_codigo_adulterado(self):
        url = reverse('publico:confirmado', args=[self.barbearia.slug, '1:abc'])
        self.assertEqual(self.client.get(url).status_code, 404)


class PwaTests(Base):
    def test_manifestos_e_service_worker(self):
        self.assertContains(self.client.get('/manifest.webmanifest'), '"start_url": "/"')
        self.assertContains(
            self.client.get(f'/agendar/{self.barbearia.slug}/manifest.webmanifest'), f'/agendar/{self.barbearia.slug}/'
        )
        resposta = self.client.get('/sw.js')
        self.assertEqual(resposta['Content-Type'], 'application/javascript')
        self.assertContains(resposta, 'offline')

    def test_agenda_publicada_pelo_barbeiro_aparece_e_a_pagina_nao_fica_guardada(self):
        # O cliente abriu a página antes de o barbeiro cadastrar a agenda.
        paulo = Barbeiro.objects.create(barbearia=self.barbearia, nome='Paulo')
        url = reverse('publico:agendar', args=[self.barbearia.slug])
        self.assertNotContains(self.client.get(url), 'Paulo')
        for dia in range(7):
            HorarioTrabalho.objects.create(barbeiro=paulo, dia_semana=dia, inicio=time(0), fim=time(23, 45))
        resposta = self.client.get(url)
        self.assertContains(resposta, f'?barbeiro={paulo.pk}')
        # Sem isso, o app instalado reabria a cópia antiga, sem o Paulo.
        self.assertIn('no-store', resposta['Cache-Control'])

    def test_versao_do_cache_muda_quando_o_css_muda(self):
        # Sem isso, quem já abriu o sistema continuaria com o CSS antigo.
        from unittest import mock

        from . import views

        antes = views.versao_dos_arquivos()
        self.assertContains(self.client.get('/sw.js'), f"'martinho-{antes}'")
        lido = pathlib.Path.read_bytes
        with mock.patch.object(pathlib.Path, 'read_bytes', lambda p: lido(p) + b'/* mudou */'):
            self.assertNotEqual(views.versao_dos_arquivos(), antes)


class ChavePixTests(Base):
    """
    A chave Pix do barbeiro aparece no passo 1 depois que o cliente o escolhe.
    A cópia em si roda no navegador (JavaScript), que o teste do Django não
    executa: aqui se confere que o botão está ligado ao campo com a chave
    certa e que o script de cópia vem junto.
    """

    CHAVE = 'ricardo@exemplo.com.br'

    def url(self, **params):
        base = reverse('publico:agendar', args=[self.barbearia.slug])
        return base + ('?' + '&'.join(f'{k}={v}' for k, v in params.items()) if params else '')

    def test_chave_do_barbeiro_escolhido_aparece_com_o_botao(self):
        self.ricardo.chave_pix = self.CHAVE
        self.ricardo.save()
        resposta = self.client.get(self.url(barbeiro=self.ricardo.pk))
        self.assertContains(resposta, 'Chave Pix de Ricardo')
        self.assertContains(resposta, f'value="{self.CHAVE}" readonly')
        self.assertContains(resposta, 'Copiar Pix')
        # Continua visível nos passos seguintes, enquanto o barbeiro está escolhido.
        self.assertContains(self.client.get(self.url(barbeiro=self.ricardo.pk, servico=self.corte.pk)), self.CHAVE)

    def test_botao_copia_a_chave_do_campo(self):
        self.ricardo.chave_pix = self.CHAVE
        self.ricardo.save()
        resposta = self.client.get(self.url(barbeiro=self.ricardo.pk))
        # O botão aponta para o campo, e o campo guarda a chave.
        self.assertContains(resposta, 'data-copiar-pix="chave-pix"')
        self.assertContains(resposta, f'id="chave-pix" type="text" value="{self.CHAVE}"')
        # Script com a cópia moderna, a alternativa para celulares antigos e a confirmação.
        self.assertContains(resposta, 'navigator.clipboard.writeText(campo.value)')
        self.assertContains(resposta, "document.execCommand('copy')")
        self.assertContains(resposta, 'Chave Pix copiada!')

    def test_chave_nao_aparece_antes_de_escolher_o_barbeiro(self):
        self.ricardo.chave_pix = self.CHAVE
        self.ricardo.save()
        resposta = self.client.get(self.url())
        self.assertContains(resposta, 'Ricardo')
        self.assertNotContains(resposta, self.CHAVE)
        self.assertNotContains(resposta, 'Copiar Pix')

    def test_sem_chave_cadastrada_nada_aparece(self):
        # Barbeiros já cadastrados ficam sem chave: a página segue como antes.
        self.assertEqual(Barbeiro.objects.get(pk=self.ricardo.pk).chave_pix, '')
        resposta = self.client.get(self.url(barbeiro=self.ricardo.pk))
        self.assertContains(resposta, 'Corte')
        self.assertNotContains(resposta, 'Chave Pix')
        self.assertNotContains(resposta, 'Copiar Pix')
        self.assertNotContains(resposta, 'data-copiar-pix')

    def test_cada_barbeiro_mostra_a_propria_chave(self):
        self.ricardo.chave_pix = self.CHAVE
        self.ricardo.save()
        paulo = Barbeiro.objects.create(barbearia=self.barbearia, nome='Paulo', chave_pix='11987654321')
        HorarioTrabalho.objects.create(barbeiro=paulo, dia_semana=3, inicio=time(9), fim=time(12))
        resposta = self.client.get(self.url(barbeiro=paulo.pk))
        self.assertContains(resposta, '11987654321')
        self.assertNotContains(resposta, self.CHAVE)

    def test_barbeiro_de_outra_barbearia_nao_aparece(self):
        outra = Barbearia.objects.create(nome='Barbearia Concorrente')
        de_fora = Barbeiro.objects.create(barbearia=outra, nome='Estranho', chave_pix='chave-de-outra-barbearia')
        HorarioTrabalho.objects.create(barbeiro=de_fora, dia_semana=3, inicio=time(9), fim=time(12))
        # O número do barbeiro de outra barbearia no endereço desta é ignorado.
        resposta = self.client.get(self.url(barbeiro=de_fora.pk))
        self.assertNotContains(resposta, 'chave-de-outra-barbearia')
        self.assertNotContains(resposta, 'Copiar Pix')
        self.assertContains(resposta, 'Ricardo')  # voltou à escolha de barbeiro
        # Na página da própria barbearia, a chave aparece normalmente.
        resposta = self.client.get(reverse('publico:agendar', args=[outra.slug]) + f'?barbeiro={de_fora.pk}')
        self.assertContains(resposta, 'chave-de-outra-barbearia')

    def test_chave_e_escapada_no_html(self):
        self.ricardo.chave_pix = '"><script>alert(1)</script>'
        self.ricardo.save()
        resposta = self.client.get(self.url(barbeiro=self.ricardo.pk))
        self.assertNotContains(resposta, '<script>alert(1)</script>')
