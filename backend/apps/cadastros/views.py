from django.contrib import messages
from django.core.files.storage import default_storage
from django.db import transaction
from django.db.models import Q
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.utils import timezone
from django.views import View
from django.views.generic import CreateView, DetailView, ListView, TemplateView, UpdateView

from apps.agenda.models import Agendamento
from apps.contas.models import Barbearia, Usuario
from apps.contas.views import DaBarbeariaMixin, SoDonoMixin

from .forms import BloqueioForm, ChavePixForm, ClienteForm, ParceiroForm, SemanaForm, ServicoForm
from .models import Barbeiro, Bloqueio, Cliente, Parceiro, Servico


class ClientesView(DaBarbeariaMixin, ListView):
    template_name = 'cadastros/clientes.html'
    context_object_name = 'clientes'
    secao = 'clientes'
    paginate_by = 50

    def get_queryset(self):
        clientes = Cliente.objects.filter(barbearia=self.barbearia).order_by('nome')
        busca = self.request.GET.get('q', '').strip()
        if busca:
            # icontains: não diferencia maiúsculas de minúsculas.
            clientes = clientes.filter(Q(nome__icontains=busca) | Q(telefone__icontains=busca))
        return clientes

    def get_context_data(self, **kwargs):
        contexto = super().get_context_data(**kwargs)
        contexto['busca'] = self.request.GET.get('q', '').strip()
        return contexto


class ClienteView(DaBarbeariaMixin, DetailView):
    """Ficha do cliente: dados, próximos horários e histórico de atendimentos."""

    template_name = 'cadastros/cliente.html'
    context_object_name = 'cliente'
    secao = 'clientes'

    def get_queryset(self):
        return Cliente.objects.filter(barbearia=self.barbearia)

    def get_context_data(self, **kwargs):
        contexto = super().get_context_data(**kwargs)
        cliente = self.object
        contexto['proximos'] = (
            cliente.agendamentos.filter(inicio__gte=timezone.now(), status=Agendamento.Status.AGENDADO)
            .select_related('barbeiro', 'servico')
            .order_by('inicio')
        )
        # prefetch_related busca os itens de todos os atendimentos numa só
        # consulta, em vez de uma consulta por atendimento.
        contexto['atendimentos'] = cliente.atendimentos.select_related('barbeiro').prefetch_related('itens')
        contexto['aniversariante'] = cliente.aniversario_em(timezone.localdate())
        contexto['whatsapp'] = cliente.link_whatsapp()
        return contexto


class FormularioClienteMixin(DaBarbeariaMixin):
    model = Cliente
    form_class = ClienteForm
    template_name = 'cadastros/cliente_form.html'
    secao = 'clientes'

    def get_queryset(self):
        return Cliente.objects.filter(barbearia=self.barbearia)

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs['barbearia'] = self.barbearia
        return kwargs

    def get_success_url(self):
        return reverse('cadastros:cliente', args=[self.object.pk])


class NovoClienteView(FormularioClienteMixin, CreateView):
    def form_valid(self, form):
        messages.success(self.request, f'{form.instance.nome} cadastrado.')
        return super().form_valid(form)


class EditarClienteView(FormularioClienteMixin, UpdateView):
    def form_valid(self, form):
        messages.success(self.request, 'Dados do cliente atualizados.')
        return super().form_valid(form)


def barbeiros_visiveis(usuario):
    """
    Barbeiros cujos horários, ausências e chave Pix o usuário pode editar:
    o dono vê todos os da barbearia; um usuário com papel "barbeiro" vê só a
    própria ficha.

    Barbeiro sem ficha ligada não vê ninguém. Antes, ele caía na regra do
    dono e via (e editava) os horários de todos: a permissão nunca pode
    "sobrar" para mais quando falta um dado.
    """
    barbeiros = Barbeiro.objects.filter(barbearia=usuario.barbearia, ativo=True)
    if usuario.papel == Usuario.Papel.BARBEIRO:
        barbeiro_do_usuario = getattr(usuario, 'barbeiro', None)
        if barbeiro_do_usuario is None:
            return barbeiros.none()
        return barbeiros.filter(pk=barbeiro_do_usuario.pk)
    return barbeiros


def sem_ficha(usuario):
    """Barbeiro cujo login não está ligado a nenhuma ficha de barbeiro."""
    return usuario.papel == Usuario.Papel.BARBEIRO and getattr(usuario, 'barbeiro', None) is None


class HorariosView(DaBarbeariaMixin, TemplateView):
    """Lista dos barbeiros com o resumo dos horários e o link da página de agendamento."""

    template_name = 'cadastros/horarios.html'
    secao = 'horarios'

    def get_context_data(self, **kwargs):
        contexto = super().get_context_data(**kwargs)
        barbeiros = list(barbeiros_visiveis(self.request.user).prefetch_related('horarios'))
        if len(barbeiros) == 1 and self.request.user.papel == Usuario.Papel.BARBEIRO:
            contexto['ir_direto'] = barbeiros[0]
        contexto['barbeiros'] = barbeiros
        contexto['sem_ficha'] = sem_ficha(self.request.user)
        contexto['link_publico'] = self.request.build_absolute_uri(
            reverse('publico:agendar', args=[self.barbearia.slug])
        )
        return contexto

    def get(self, request, *args, **kwargs):
        contexto = self.get_context_data(**kwargs)
        if 'ir_direto' in contexto:
            return redirect('cadastros:horarios_barbeiro', contexto['ir_direto'].pk)
        return self.render_to_response(contexto)


class HorariosBarbeiroView(DaBarbeariaMixin, TemplateView):
    """Turnos da semana e folgas de um barbeiro."""

    template_name = 'cadastros/horarios_barbeiro.html'
    secao = 'horarios'

    def dispatch(self, request, *args, **kwargs):
        if request.user.is_authenticated and request.user.barbearia_id:
            self.barbeiro = get_object_or_404(barbeiros_visiveis(request.user), pk=kwargs['pk'])
        return super().dispatch(request, *args, **kwargs)

    def get_context_data(self, **kwargs):
        contexto = super().get_context_data(**kwargs)
        contexto.setdefault('semana', SemanaForm(barbeiro=self.barbeiro))
        contexto.setdefault('folga', BloqueioForm(barbeiro=self.barbeiro))
        contexto['barbeiro'] = self.barbeiro
        contexto['folgas'] = self.barbeiro.bloqueios.filter(data_fim__gte=timezone.localdate())
        return contexto

    def post(self, request, *args, **kwargs):
        if request.POST.get('acao') == 'folga':
            form = BloqueioForm(request.POST, barbeiro=self.barbeiro)
            if form.is_valid():
                form.save()
                messages.success(request, f'Folga registrada: {form.instance}.')
                return redirect(request.path)
            return self.render_to_response(self.get_context_data(folga=form))
        form = SemanaForm(request.POST, barbeiro=self.barbeiro)
        if form.is_valid():
            form.save()
            messages.success(request, f'Horários de {self.barbeiro} salvos.')
            return redirect(request.path)
        return self.render_to_response(self.get_context_data(semana=form))


class RemoverFolgaView(DaBarbeariaMixin, View):
    def post(self, request, pk, folga):
        barbeiro = get_object_or_404(barbeiros_visiveis(request.user), pk=pk)
        get_object_or_404(Bloqueio, pk=folga, barbeiro=barbeiro).delete()
        messages.success(request, 'Folga removida.')
        return redirect('cadastros:horarios_barbeiro', pk)


# ---------- Serviços e preços (só o dono) ----------


class ServicosView(SoDonoMixin, ListView):
    template_name = 'cadastros/servicos.html'
    context_object_name = 'servicos'
    secao = 'configuracoes'

    def get_queryset(self):
        # Ativos primeiro (o "-" inverte a ordem: True antes de False).
        return Servico.objects.filter(barbearia=self.barbearia).order_by('-ativo', 'nome')


class FormularioServicoMixin(SoDonoMixin):
    model = Servico
    form_class = ServicoForm
    template_name = 'cadastros/servico_form.html'
    secao = 'configuracoes'

    def get_queryset(self):
        # Na edição, um serviço de outra barbearia não é encontrado (404).
        return Servico.objects.filter(barbearia=self.barbearia)

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs['barbearia'] = self.barbearia
        return kwargs

    def get_success_url(self):
        return reverse('cadastros:servicos')


class NovoServicoView(FormularioServicoMixin, CreateView):
    def form_valid(self, form):
        messages.success(self.request, f'Serviço {form.instance.nome} cadastrado.')
        return super().form_valid(form)


class EditarServicoView(FormularioServicoMixin, UpdateView):
    def form_valid(self, form):
        messages.success(self.request, f'Serviço {form.instance.nome} atualizado.')
        return super().form_valid(form)


# ---------- Parceiros (só o dono, e só com o recurso liberado) ----------


class ParceirosMixin(SoDonoMixin):
    """
    Com o recurso desligado para a barbearia, as telas de parceiros não
    existem para ela (404), mesmo digitando o endereço.
    """

    secao = 'configuracoes'

    def dispatch(self, request, *args, **kwargs):
        usuario = request.user
        if usuario.is_authenticated and usuario.barbearia_id and not usuario.barbearia.parceiros_habilitado:
            raise Http404
        return super().dispatch(request, *args, **kwargs)

    def get_queryset(self):
        return Parceiro.objects.filter(barbearia=self.barbearia)


class ParceirosView(ParceirosMixin, ListView):
    template_name = 'cadastros/parceiros.html'
    context_object_name = 'parceiros'

    def get_context_data(self, **kwargs):
        contexto = super().get_context_data(**kwargs)
        contexto['limite'] = self.barbearia.limite_parceiros
        contexto['pode_cadastrar'] = len(contexto['parceiros']) < self.barbearia.limite_parceiros
        return contexto


class FormularioParceiroMixin(ParceirosMixin):
    model = Parceiro
    form_class = ParceiroForm
    template_name = 'cadastros/parceiro_form.html'

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs['barbearia'] = self.barbearia
        return kwargs

    def get_success_url(self):
        return reverse('cadastros:parceiros')


class NovoParceiroView(FormularioParceiroMixin, CreateView):
    def form_valid(self, form):
        # O limite é conferido de novo na hora de gravar, com a barbearia
        # travada (select_for_update): dois envios ao mesmo tempo não passam
        # do limite.
        with transaction.atomic():
            barbearia = Barbearia.objects.select_for_update().get(pk=self.barbearia.pk)
            if Parceiro.objects.filter(barbearia=barbearia).count() >= barbearia.limite_parceiros:
                form.add_error(None, f'O limite é de {barbearia.limite_parceiros} parceiros. Remova um para cadastrar outro.')
                return self.form_invalid(form)
            resposta = super().form_valid(form)
        messages.success(self.request, f'Parceiro {form.instance.nome} cadastrado.')
        return resposta


class EditarParceiroView(FormularioParceiroMixin, UpdateView):
    def form_valid(self, form):
        messages.success(self.request, f'Parceiro {form.instance.nome} atualizado.')
        return super().form_valid(form)


class RemoverParceiroView(ParceirosMixin, View):
    def post(self, request, pk):
        parceiro = get_object_or_404(self.get_queryset(), pk=pk)
        arquivo = parceiro.logo.name
        parceiro.delete()
        # A linha do banco sai primeiro; o arquivo da logo é apagado em seguida.
        default_storage.delete(arquivo)
        messages.success(request, f'Parceiro {parceiro.nome} removido.')
        return redirect('cadastros:parceiros')


# ---------- Configurações (painel) e chaves Pix ----------


class ConfiguracoesView(DaBarbeariaMixin, TemplateView):
    """
    Painel com os cartões de configuração. O que aparece depende do papel,
    mas cada tela de destino confere a permissão de novo por conta própria:
    o painel só organiza a navegação, não é ele que protege nada.

    - Dono: Serviços, Parceiros (se liberado) e Chaves Pix da equipe.
    - Barbeiro: vai direto para a própria chave Pix (é a única opção dele).
    """

    template_name = 'cadastros/configuracoes.html'
    secao = 'configuracoes'

    def get(self, request, *args, **kwargs):
        usuario = request.user
        if not usuario.e_dono and not sem_ficha(usuario):
            meu = barbeiros_visiveis(usuario).first()
            if meu is not None:
                return redirect('cadastros:editar_chave_pix', meu.pk)
        return super().get(request, *args, **kwargs)

    def get_context_data(self, **kwargs):
        contexto = super().get_context_data(**kwargs)
        usuario = self.request.user
        contexto['sem_ficha'] = sem_ficha(usuario)
        if usuario.e_dono:
            servicos = Servico.objects.filter(barbearia=self.barbearia)
            contexto['servicos_ativos'] = servicos.filter(ativo=True).count()
            contexto['servicos_desativados'] = servicos.filter(ativo=False).count()
            if self.barbearia.parceiros_habilitado:
                contexto['parceiros_total'] = Parceiro.objects.filter(barbearia=self.barbearia).count()
                contexto['parceiros_limite'] = self.barbearia.limite_parceiros
            equipe = barbeiros_visiveis(usuario)
            contexto['barbeiros_total'] = equipe.count()
            contexto['barbeiros_com_pix'] = equipe.exclude(chave_pix='').count()
        return contexto


class ChavesPixView(DaBarbeariaMixin, ListView):
    """Lista de barbeiros com a chave Pix de cada um (o dono vê a equipe toda)."""

    template_name = 'cadastros/chaves_pix.html'
    context_object_name = 'barbeiros'
    secao = 'configuracoes'

    def get_queryset(self):
        return barbeiros_visiveis(self.request.user)

    def get(self, request, *args, **kwargs):
        # O barbeiro não tem lista: só existe a chave dele.
        if not request.user.e_dono:
            return redirect('cadastros:configuracoes')
        return super().get(request, *args, **kwargs)


class EditarChavePixView(DaBarbeariaMixin, UpdateView):
    """
    Cadastrar, trocar ou apagar a chave Pix de um barbeiro.

    Quem pode editar qual barbeiro vem de `barbeiros_visiveis`, a mesma regra
    dos horários: o dono edita qualquer barbeiro da própria barbearia; o
    barbeiro, só a própria ficha. Um id de outro barbeiro (ou de outra
    barbearia) no endereço não é encontrado: 404.
    """

    form_class = ChavePixForm
    template_name = 'cadastros/chave_pix_form.html'
    context_object_name = 'barbeiro'
    secao = 'configuracoes'

    def get_queryset(self):
        return barbeiros_visiveis(self.request.user)

    def get_context_data(self, **kwargs):
        contexto = super().get_context_data(**kwargs)
        # "Minha chave Pix" quando a ficha é do próprio usuário; senão, "de Fulano".
        contexto['e_minha'] = self.object.usuario_id == self.request.user.pk
        return contexto

    def form_valid(self, form):
        chave = form.cleaned_data['chave_pix']
        if chave:
            messages.success(self.request, f'Chave Pix de {self.object.nome} salva: {chave}')
        else:
            messages.success(self.request, f'Chave Pix de {self.object.nome} apagada. A página de agendamento não mostra Pix.')
        return super().form_valid(form)

    def get_success_url(self):
        return reverse('cadastros:editar_chave_pix', args=[self.object.pk])
