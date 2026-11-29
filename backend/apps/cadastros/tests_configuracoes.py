"""
Aba Configurações e chaves Pix: o que cada perfil pode ver e alterar.

Toda permissão é testada pelo endereço, como alguém que digita a URL ou
envia o formulário à mão, e não só pelo que aparece na tela.
"""

from decimal import Decimal

from django.test import TestCase

from apps.contas.models import Barbearia, Usuario

from .models import Barbeiro, HorarioTrabalho, Parceiro, Servico

SENHA = 'senha-de-teste-123'


class Base(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.minha = Barbearia.objects.create(nome='Minha', parceiros_habilitado=True)
        cls.outra = Barbearia.objects.create(nome='Outra', parceiros_habilitado=True)

        cls.dono = Usuario.objects.create_user('dono', password=SENHA, barbearia=cls.minha)
        cls.u_ricardo = Usuario.objects.create_user('ricardo', password=SENHA, barbearia=cls.minha, papel=Usuario.Papel.BARBEIRO)
        cls.u_paulo = Usuario.objects.create_user('paulo', password=SENHA, barbearia=cls.minha, papel=Usuario.Papel.BARBEIRO)
        # Papel "barbeiro", mas o login não foi ligado a nenhuma ficha.
        cls.u_sem_ficha = Usuario.objects.create_user('solto', password=SENHA, barbearia=cls.minha, papel=Usuario.Papel.BARBEIRO)

        cls.ricardo = Barbeiro.objects.create(barbearia=cls.minha, nome='Ricardo', usuario=cls.u_ricardo, chave_pix='ricardo@pix.com')
        cls.paulo = Barbeiro.objects.create(barbearia=cls.minha, nome='Paulo', usuario=cls.u_paulo, chave_pix='11999990000')
        cls.sem_login = Barbeiro.objects.create(barbearia=cls.minha, nome='Zé')

        cls.dono_de_fora = Usuario.objects.create_user('dono2', password=SENHA, barbearia=cls.outra)
        cls.de_fora = Barbeiro.objects.create(barbearia=cls.outra, nome='Barbeiro de fora', chave_pix='fora@pix.com')

        cls.corte = Servico.objects.create(barbearia=cls.minha, nome='Corte', preco=Decimal('40.00'), duracao_minutos=30)
        cls.parceiro = Parceiro.objects.create(barbearia=cls.minha, nome='Loja', logo='parceiros/x/logo.png')

    def chave(self, barbeiro):
        barbeiro.refresh_from_db()
        return barbeiro.chave_pix


class MenuTests(Base):
    def test_menu_tem_configuracoes_e_nao_tem_mais_servicos_nem_parceiros(self):
        for usuario in (self.dono, self.u_ricardo):
            self.client.force_login(usuario)
            resposta = self.client.get('/clientes/')
            self.assertContains(resposta, 'href="/configuracoes/"')
            self.assertNotContains(resposta, 'href="/servicos/"')
            self.assertNotContains(resposta, 'href="/parceiros/"')

    def test_sem_login_vai_para_a_tela_de_entrar(self):
        for endereco in ('/configuracoes/', '/configuracoes/pix/', f'/configuracoes/pix/{self.ricardo.pk}/'):
            resposta = self.client.get(endereco)
            self.assertEqual(resposta.status_code, 302, endereco)
            self.assertTrue(resposta['Location'].startswith('/entrar/'), endereco)


class PainelDoDonoTests(Base):
    def setUp(self):
        self.client.force_login(self.dono)

    def test_dono_ve_os_tres_cartoes(self):
        resposta = self.client.get('/configuracoes/')
        self.assertContains(resposta, 'href="/servicos/"')
        self.assertContains(resposta, 'href="/parceiros/"')
        self.assertContains(resposta, 'href="/configuracoes/pix/"')
        self.assertContains(resposta, '2 de 3 barbeiros')  # Ricardo e Paulo têm chave; o Zé não

    def test_sem_parceiros_liberados_o_cartao_some(self):
        Barbearia.objects.filter(pk=self.minha.pk).update(parceiros_habilitado=False)
        resposta = self.client.get('/configuracoes/')
        self.assertNotContains(resposta, 'href="/parceiros/"')
        self.assertContains(resposta, 'href="/servicos/"')

    def test_enderecos_antigos_continuam_funcionando(self):
        self.assertEqual(self.client.get('/servicos/').status_code, 200)
        self.assertEqual(self.client.get('/parceiros/').status_code, 200)


class ChavePixDoDonoTests(Base):
    def setUp(self):
        self.client.force_login(self.dono)

    def test_lista_mostra_a_equipe_so_da_propria_barbearia(self):
        resposta = self.client.get('/configuracoes/pix/')
        self.assertContains(resposta, 'ricardo@pix.com')
        self.assertContains(resposta, '11999990000')
        self.assertContains(resposta, 'Zé')
        self.assertNotContains(resposta, 'fora@pix.com')
        self.assertNotContains(resposta, 'Barbeiro de fora')

    def test_dono_cadastra_chave_de_barbeiro_sem_chave(self):
        resposta = self.client.post(f'/configuracoes/pix/{self.sem_login.pk}/', {'chave_pix': '  ze@pix.com  '})
        self.assertRedirects(resposta, f'/configuracoes/pix/{self.sem_login.pk}/')
        self.assertEqual(self.chave(self.sem_login), 'ze@pix.com')  # espaços das pontas saem

    def test_dono_troca_e_apaga_a_chave_de_um_barbeiro(self):
        self.client.post(f'/configuracoes/pix/{self.paulo.pk}/', {'chave_pix': 'paulo@novo.com'})
        self.assertEqual(self.chave(self.paulo), 'paulo@novo.com')
        self.client.post(f'/configuracoes/pix/{self.paulo.pk}/', {'chave_pix': ''})
        self.assertEqual(self.chave(self.paulo), '')

    def test_dono_nao_alcanca_barbeiro_de_outra_barbearia(self):
        self.assertEqual(self.client.get(f'/configuracoes/pix/{self.de_fora.pk}/').status_code, 404)
        self.assertEqual(self.client.post(f'/configuracoes/pix/{self.de_fora.pk}/', {'chave_pix': 'golpe@pix.com'}).status_code, 404)
        self.assertEqual(self.chave(self.de_fora), 'fora@pix.com')

    def test_outros_dados_do_barbeiro_nao_mudam_por_esta_tela(self):
        self.client.post(f'/configuracoes/pix/{self.ricardo.pk}/', {
            'chave_pix': 'r@pix.com', 'nome': 'Outro nome', 'ativo': '', 'usuario': self.u_paulo.pk,
            'barbearia': self.outra.pk,
        })
        self.ricardo.refresh_from_db()
        self.assertEqual(self.ricardo.chave_pix, 'r@pix.com')
        self.assertEqual(self.ricardo.nome, 'Ricardo')
        self.assertTrue(self.ricardo.ativo)
        self.assertEqual(self.ricardo.usuario, self.u_ricardo)
        self.assertEqual(self.ricardo.barbearia, self.minha)

    def test_chave_maior_que_o_limite_e_recusada(self):
        resposta = self.client.post(f'/configuracoes/pix/{self.ricardo.pk}/', {'chave_pix': 'x' * 78})
        self.assertEqual(resposta.status_code, 200)
        self.assertEqual(self.chave(self.ricardo), 'ricardo@pix.com')

    def test_dono_de_outra_barbearia_nao_alcanca_meus_barbeiros(self):
        self.client.force_login(self.dono_de_fora)
        self.assertEqual(self.client.post(f'/configuracoes/pix/{self.ricardo.pk}/', {'chave_pix': 'golpe@pix.com'}).status_code, 404)
        self.assertEqual(self.chave(self.ricardo), 'ricardo@pix.com')
        self.assertNotContains(self.client.get('/configuracoes/pix/'), 'ricardo@pix.com')


class ChavePixDoBarbeiroTests(Base):
    def setUp(self):
        self.client.force_login(self.u_ricardo)

    def test_configuracoes_leva_direto_para_a_propria_chave(self):
        self.assertRedirects(self.client.get('/configuracoes/'), f'/configuracoes/pix/{self.ricardo.pk}/')
        resposta = self.client.get(f'/configuracoes/pix/{self.ricardo.pk}/')
        self.assertContains(resposta, 'Minha chave Pix')
        self.assertContains(resposta, 'ricardo@pix.com')

    def test_barbeiro_troca_e_apaga_a_propria_chave(self):
        self.client.post(f'/configuracoes/pix/{self.ricardo.pk}/', {'chave_pix': 'novo@pix.com'})
        self.assertEqual(self.chave(self.ricardo), 'novo@pix.com')
        self.client.post(f'/configuracoes/pix/{self.ricardo.pk}/', {'chave_pix': ''})
        self.assertEqual(self.chave(self.ricardo), '')

    def test_barbeiro_nao_ve_nem_altera_a_chave_de_colega(self):
        self.assertEqual(self.client.get(f'/configuracoes/pix/{self.paulo.pk}/').status_code, 404)
        self.assertEqual(self.client.post(f'/configuracoes/pix/{self.paulo.pk}/', {'chave_pix': 'golpe@pix.com'}).status_code, 404)
        self.assertEqual(self.client.post(f'/configuracoes/pix/{self.sem_login.pk}/', {'chave_pix': 'golpe@pix.com'}).status_code, 404)
        self.assertEqual(self.client.post(f'/configuracoes/pix/{self.de_fora.pk}/', {'chave_pix': 'golpe@pix.com'}).status_code, 404)
        self.assertEqual(self.chave(self.paulo), '11999990000')
        self.assertEqual(self.chave(self.sem_login), '')
        self.assertEqual(self.chave(self.de_fora), 'fora@pix.com')

    def test_barbeiro_nao_tem_a_lista_da_equipe(self):
        self.assertRedirects(self.client.get('/configuracoes/pix/'), '/configuracoes/', target_status_code=302)
        resposta = self.client.get(f'/configuracoes/pix/{self.ricardo.pk}/')
        self.assertNotContains(resposta, '11999990000')
        self.assertNotContains(resposta, 'Paulo')

    def test_barbeiro_nao_ve_cartoes_do_dono(self):
        resposta = self.client.get('/configuracoes/', follow=True)
        self.assertNotContains(resposta, 'href="/servicos/"')
        self.assertNotContains(resposta, 'href="/parceiros/"')


class BarbeiroBarradoNasTelasDoDonoTests(Base):
    """Serviços e Parceiros continuam só do dono, mesmo digitando o endereço."""

    def setUp(self):
        self.client.force_login(self.u_ricardo)

    def test_servicos_403_em_todos_os_enderecos(self):
        dados = {'nome': 'Corte', 'preco': '1,00', 'duracao_minutos': '5', 'ativo': ''}
        self.assertEqual(self.client.get('/servicos/').status_code, 403)
        self.assertEqual(self.client.get('/servicos/novo/').status_code, 403)
        self.assertEqual(self.client.post('/servicos/novo/', dict(dados, nome='Novo')).status_code, 403)
        self.assertEqual(self.client.get(f'/servicos/{self.corte.pk}/editar/').status_code, 403)
        self.assertEqual(self.client.post(f'/servicos/{self.corte.pk}/editar/', dados).status_code, 403)
        self.corte.refresh_from_db()
        self.assertEqual((self.corte.preco, self.corte.duracao_minutos, self.corte.ativo), (Decimal('40.00'), 30, True))
        self.assertFalse(Servico.objects.filter(nome='Novo').exists())

    def test_parceiros_403_em_todos_os_enderecos(self):
        self.assertEqual(self.client.get('/parceiros/').status_code, 403)
        self.assertEqual(self.client.get('/parceiros/novo/').status_code, 403)
        self.assertEqual(self.client.post('/parceiros/novo/', {'nome': 'X'}).status_code, 403)
        self.assertEqual(self.client.get(f'/parceiros/{self.parceiro.pk}/editar/').status_code, 403)
        self.assertEqual(self.client.post(f'/parceiros/{self.parceiro.pk}/editar/', {'nome': 'Mudou'}).status_code, 403)
        self.assertEqual(self.client.post(f'/parceiros/{self.parceiro.pk}/remover/').status_code, 403)
        self.parceiro.refresh_from_db()
        self.assertEqual(self.parceiro.nome, 'Loja')


class BarbeiroSemFichaTests(Base):
    """Papel "barbeiro" sem ficha ligada: não alcança nada de ninguém."""

    def setUp(self):
        self.client.force_login(self.u_sem_ficha)

    def test_configuracoes_mostra_aviso_e_nenhuma_chave(self):
        resposta = self.client.get('/configuracoes/')
        self.assertContains(resposta, 'Seu login não está ligado a um barbeiro')
        self.assertNotContains(resposta, 'ricardo@pix.com')

    def test_nao_altera_chave_de_ninguem(self):
        for barbeiro in (self.ricardo, self.paulo, self.sem_login):
            self.assertEqual(self.client.post(f'/configuracoes/pix/{barbeiro.pk}/', {'chave_pix': 'golpe@pix.com'}).status_code, 404)
        self.assertEqual(self.chave(self.ricardo), 'ricardo@pix.com')

    def test_nao_ve_nem_edita_horarios_dos_outros(self):
        resposta = self.client.get('/horarios/')
        self.assertContains(resposta, 'Seu login não está ligado a um barbeiro')
        self.assertNotContains(resposta, f'/horarios/{self.ricardo.pk}/')
        self.assertEqual(self.client.get(f'/horarios/{self.ricardo.pk}/').status_code, 404)
        semana = {'acao': 'semana', 'd0_ativo': 'on', 'd0_inicio1': '09:00', 'd0_fim1': '12:00'}
        self.assertEqual(self.client.post(f'/horarios/{self.ricardo.pk}/', semana).status_code, 404)
        self.assertFalse(HorarioTrabalho.objects.filter(barbeiro=self.ricardo).exists())

    def test_nao_registra_ausencia_dos_outros_na_agenda(self):
        self.assertEqual(self.client.post(f'/ausencias/barbeiro/{self.ricardo.pk}/marcar/', {}).status_code, 404)
        self.assertFalse(self.ricardo.bloqueios.exists())


class PaginaPublicaTests(Base):
    def test_chave_trocada_aparece_na_pagina_de_agendamento(self):
        # A página só mostra barbeiros com horário cadastrado.
        from datetime import time
        for dia in range(7):
            HorarioTrabalho.objects.create(barbeiro=self.ricardo, dia_semana=dia, inicio=time(0, 0), fim=time(23, 45))
        self.client.force_login(self.u_ricardo)
        self.client.post(f'/configuracoes/pix/{self.ricardo.pk}/', {'chave_pix': 'trocada@pix.com'})
        self.client.logout()
        resposta = self.client.get(f'/agendar/{self.minha.slug}/?barbeiro={self.ricardo.pk}')
        self.assertContains(resposta, 'trocada@pix.com')
        self.assertNotContains(resposta, 'ricardo@pix.com')
