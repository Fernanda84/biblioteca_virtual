from django.shortcuts import render, redirect, get_object_or_404
from django.template.loader import render_to_string
from django.contrib.auth.decorators import login_required, permission_required, user_passes_test
from django.contrib.auth import authenticate, login as auth_login, logout as auth_logout, get_user_model
from django.http import HttpResponseRedirect, JsonResponse
from django.views.decorators.http import require_GET, require_POST, require_http_methods
from django.views.decorators.csrf import ensure_csrf_cookie
from django.urls import reverse
from django.contrib import messages
from django.contrib.messages import get_messages
from django.contrib.auth.forms import AuthenticationForm
from django.core.paginator import Paginator
from .models import Livro, Emprestimo
from .forms import LivroForm, EmprestimoForm, CadastroForm, UserEditForm
from django.db.models import Q, Count
from datetime import date, timedelta
import time 

User = get_user_model()


def _pode_editar_livro(user):
    return user.is_staff or user.is_superuser or user.has_perm('biblioteca_virtual.change_livro')


def _pode_excluir_livro(user):
    return user.is_staff or user.is_superuser or user.has_perm('biblioteca_virtual.delete_livro')

def index(request):
    if request.user.is_authenticated:
        return redirect('inicio') 
    return render(request, "index.html")

def cadastro(request):
    if request.method == 'POST':
        form = CadastroForm(request.POST)
        if form.is_valid():
            form.save()
            return redirect('login') 
    else:
        form = CadastroForm()
    
    return render(request, 'registration/cadastro.html', {'form': form})
def login_view(request):
    if request.user.is_authenticated:
        return redirect('inicio')
    
    if request.method == "POST":
        form = AuthenticationForm(request, data=request.POST)
        if form.is_valid():
            user = form.get_user()
            auth_login(request, user)
            
            nome_exibicao = getattr(user, 'nome', None) or user.get_full_name() or user.username
            messages.success(request, f"Bem-vindo, {nome_exibicao}!")
            
            next_url = request.GET.get('next', 'inicio')
            return redirect(next_url)
        else:
            messages.error(request, "Usuário ou senha incorretos.")
    else:
        form = AuthenticationForm()

    return render(request, "registration/login.html", {"form": form})


def logout_view(request):
    auth_logout(request)
    messages.success(request, "Você saiu do sistema com sucesso.")
    return redirect('index')

@login_required
@ensure_csrf_cookie
def inicio(request):
    contexto = _contexto_livros(request)
    return render(request, 'inicio.html', contexto)


def _contexto_livros(request):
    livros = Livro.objects.all().prefetch_related('editora').order_by('titulo', 'pk')
    pesquisa = request.GET.get('q', '').strip()
    if pesquisa:
        generos = [codigo for codigo, nome in Livro._meta.get_field('genero').choices
                   if pesquisa.casefold() in str(nome).casefold()]
        livros = livros.filter(
            Q(titulo__icontains=pesquisa) |
            Q(autor__icontains=pesquisa) |
            Q(genero__icontains=pesquisa) |
            Q(genero__in=generos) |
            Q(editora__editora__icontains=pesquisa)
        ).distinct()

    genero = request.GET.get('genero', '').strip()
    if genero:
        livros = livros.filter(genero=genero).distinct()

    disponibilidade = request.GET.get('disponibilidade', '').strip()
    ids_emprestados = Emprestimo.objects.filter(devolvido=False).values_list('livro_id', flat=True)
    if disponibilidade == 'disponivel':
        livros = livros.exclude(pk__in=ids_emprestados)
    elif disponibilidade == 'emprestado':
        livros = livros.filter(pk__in=ids_emprestados)

    emprestimos_ativos = Emprestimo.objects.filter(devolvido=False)
    if request.user.is_authenticated and not (request.user.is_staff or request.user.is_superuser):
        emprestimos_ativos = emprestimos_ativos.filter(usuario=request.user)
    livros_devoluiveis_ids = set(emprestimos_ativos.values_list('livro_id', flat=True))
    paginator = Paginator(livros.distinct().order_by('titulo', 'pk'), 9)
    page_obj = paginator.get_page(request.GET.get('page', 1))
    return {
        'page_obj': page_obj,
        'livros_paginados': page_obj,
        'livros_devoluiveis_ids': livros_devoluiveis_ids,
        'generos': Livro._meta.get_field('genero').choices,
        'classificacoes': Livro._meta.get_field('classificacao').choices,
        'editoras': Livro._meta.get_field('editora').remote_field.model.objects.all(),
        'ano_maximo': date.today().year + 1,
        'has_next': page_obj.has_next(),
        'next_page': page_obj.next_page_number() if page_obj.has_next() else None,
        'total_encontrados': paginator.count,
        'exibindo': page_obj.end_index(),
        'filtros': {
            'q': pesquisa,
            'genero': genero,
            'disponibilidade': disponibilidade,
        },
    }


@login_required
@require_GET
def ajax_filtrar_livros(request):
    contexto = _contexto_livros(request)
    html = render_to_string('partials/_livros_grid.html', contexto, request=request)
    html_lista = render_to_string('partials/_livros_list_rows.html', contexto, request=request)
    return JsonResponse({
        'html': html,
        'html_lista': html_lista,
        'has_next': contexto['has_next'],
        'next_page': contexto['next_page'],
        'total_encontrados': contexto['total_encontrados'],
    })


@login_required
@require_POST
def ajax_emprestar_livro(request, livro_id):
    livro = get_object_or_404(Livro, pk=livro_id)
    if not livro.esta_disponivel:
        return JsonResponse({'sucesso': False, 'erro': 'Este livro já está emprestado.'}, status=409)
    Emprestimo.objects.create(usuario=request.user, livro=livro, devolvido=False)
    return JsonResponse({'sucesso': True, 'livro_id': livro.id})


@login_required
@require_POST
def ajax_devolver_livro(request, livro_id):
    livro = get_object_or_404(Livro, pk=livro_id)
    emprestimo = Emprestimo.objects.filter(livro=livro, devolvido=False)
    if not (request.user.is_staff or request.user.is_superuser):
        emprestimo = emprestimo.filter(usuario=request.user)
    emprestimo = emprestimo.order_by('-data', '-pk').first()
    if emprestimo is None:
        return JsonResponse(
            {'sucesso': False, 'erro': 'Empréstimo ativo não encontrado.'},
            status=400,
        )
    emprestimo.devolvido = True
    # data_devolucao é a data prevista no modelo, portanto deve ser preservada.
    emprestimo.save(update_fields=['devolvido'])
    return JsonResponse({'sucesso': True, 'livro_id': livro.id})


@login_required
@require_GET
def ajax_detalhes_livro(request, livro_id):
    livro = get_object_or_404(Livro.objects.prefetch_related('editora'), pk=livro_id)
    emprestado_pelo_usuario = Emprestimo.objects.filter(
        livro=livro, usuario=request.user, devolvido=False
    ).exists()
    return JsonResponse({
        'id': livro.id,
        'titulo': livro.titulo,
        'autor': livro.autor,
        'editoras': livro.editoras_str or '-',
        'genero': livro.get_genero_display(),
        'ano': livro.publicacao,
        'isbn': livro.isbn,
        'classificacao': livro.get_classificacao_display(),
        'quantidade': livro.quantidade,
        'sinopse': livro.sinopse or 'Sinopse não informada.',
        'capa': request.build_absolute_uri(livro.capa.url) if livro.capa else '',
        'disponivel': livro.esta_disponivel,
        'emprestado_pelo_usuario': emprestado_pelo_usuario,
    })


@login_required
@require_http_methods(["GET", "POST"])
def ajax_editar_livro(request, livro_id):
    if not _pode_editar_livro(request.user):
        return JsonResponse({'sucesso': False, 'erro': 'Permissão negada.'}, status=403)

    livro = get_object_or_404(Livro.objects.prefetch_related('editora'), pk=livro_id)
    if request.method == 'GET':
        return JsonResponse({
            'id': livro.id,
            'titulo': livro.titulo,
            'autor': livro.autor,
            'editoras': list(livro.editora.values_list('id', flat=True)),
            'isbn': livro.isbn,
            'publicacao': livro.publicacao,
            'classificacao': livro.classificacao,
            'genero': livro.genero,
            'sinopse': livro.sinopse or '',
            'quantidade': livro.quantidade,
            'capa': livro.capa.url if livro.capa else '',
        })

    form = LivroForm(request.POST, request.FILES, instance=livro)
    if not form.is_valid():
        return JsonResponse({
            'sucesso': False,
            'erro': 'Verifique os campos informados.',
            'erros': form.errors.get_json_data(),
        }, status=400)

    livro = form.save()
    return JsonResponse({
        'sucesso': True,
        'livro_id': livro.id,
        'livro': {
            'titulo': livro.titulo,
            'autor': livro.autor,
            'editoras': livro.editoras_str,
            'genero': livro.get_genero_display(),
            'publicacao': livro.publicacao,
            'isbn': livro.isbn,
            'classificacao': livro.get_classificacao_display(),
            'quantidade': livro.quantidade,
            'sinopse': livro.sinopse or '',
            'capa': livro.capa.url if livro.capa else '',
        },
    })


@login_required
@require_POST
def ajax_excluir_livro(request, livro_id):
    if not _pode_excluir_livro(request.user):
        return JsonResponse({'sucesso': False, 'erro': 'Permissão negada.'}, status=403)

    livro = get_object_or_404(Livro, pk=livro_id)
    if Emprestimo.objects.filter(livro=livro, devolvido=False).exists():
        return JsonResponse({
            'sucesso': False,
            'erro': 'Não é possível excluir um livro que está emprestado no momento.',
        }, status=400)
    livro.delete()
    return JsonResponse({'sucesso': True, 'livro_id': livro_id})

def ajax_livros(request):
    time.sleep(2) 
    
    livros_list = Livro.objects.all().prefetch_related('editora').order_by("titulo")
    
    pesquisa = request.GET.get("q")
    if pesquisa:
        livros_list = Livro.objects.filter(
            Q(autor__icontains=pesquisa) |  
            Q(titulo__icontains=pesquisa) |
            Q(sinopse__icontains=pesquisa) |
            Q(genero__icontains=pesquisa) |
            Q(editora__editora__icontains=pesquisa)
        ).distinct()
    
    paginator = Paginator(livros_list, 9)
    page_number = request.GET.get('page')
    livros_paginados = paginator.get_page(page_number)
    
    livros_devoluiveis_ids = set()
    if request.user.is_authenticated:
        emprestimos_ativos = Emprestimo.objects.filter(devolvido=False)
        if not (request.user.is_staff or request.user.is_superuser):
            emprestimos_ativos = emprestimos_ativos.filter(usuario=request.user)
        livros_devoluiveis_ids = set(emprestimos_ativos.values_list('livro_id', flat=True))
    return render(request, "partials/_livros_grid.html", {
        'page_obj': livros_paginados,
        'livros_paginados': livros_paginados,
        'livros_devoluiveis_ids': livros_devoluiveis_ids,
    })

@login_required
def detalhar_livro(request, id_livro):
    livro = get_object_or_404(Livro, pk=id_livro)
    livro.disponivel = livro.esta_disponivel
    return render(request, "detalhar_livro.html", {"livro": livro})

@login_required
def ajax_detalhar_livro(request, id_livro):
    livro = get_object_or_404(Livro, pk=id_livro)
    livro.disponivel = livro.esta_disponivel
    return render(request, "partials/_card_livro.html", {"livro": livro})


@login_required
@user_passes_test(lambda u: u.is_staff)
def cadastro_livro(request):
    if request.method == 'POST':
        form = LivroForm(request.POST, request.FILES)
        if form.is_valid():
            livro = form.save()
            messages.success(request, f'Livro "{livro.titulo}" cadastrado com sucesso!')
            return redirect('gerenciar_livros')
        else:
            messages.error(request, 'Erro ao cadastrar livro. Verifique os campos.')
    else:
        form = LivroForm()
    return render(request, 'cadastro_livro.html', {'form': form})

def lista_livros(request):
    livros = Livro.objects.all()
    form = FiltroLivrosForm(request.GET)

    if form.is_valid():
        busca = form.cleaned_data.get('q')
        genero = form.cleaned_data.get('genero')

        if busca:
            livros = livros.filter(
                Q(titulo__icontains=busca) | Q(autor__icontains=busca)
            )

        if genero:
            livros = livros.filter(genero=genero)

    context = {
        'livros': livros,
        'form': form,
    }
    return render(request, 'biblioteca/lista_livros.html', context)
    
@login_required
@user_passes_test(lambda u: u.is_staff)
def editar_livro(request, id_livro):
    livro = get_object_or_404(Livro, id=id_livro)
    
    if request.method == 'POST':
        form = LivroForm(request.POST, request.FILES, instance=livro)
        if form.is_valid():
            form.save()
            return redirect('lista_livros')
    else:
        form = LivroForm(instance=livro)
    return render(request, 'editar_livro.html', {'form': form, 'livro': livro})

@login_required
@user_passes_test(lambda u: u.is_staff)
def deletar_livro(request, id_livro):
    livro = get_object_or_404(Livro, pk=id_livro)
    emprestimos_ativos = Emprestimo.objects.filter(livro=livro, devolvido=False)
    
    if request.method == "POST":
        if emprestimos_ativos.exists():
            messages.error(request, f'Não é possível excluir "{livro.titulo}" pois está emprestado.')
            return redirect('gerenciar_livros')
        
        titulo = livro.titulo
        livro.delete()
        messages.success(request, f'Livro "{titulo}" removido com sucesso!')
        return redirect("gerenciar_livros")
    
    context = {
        'livro': livro,
        'tem_emprestimos': emprestimos_ativos.exists(),
    }
    return render(request, "deletar_livro.html", context)

@login_required
@user_passes_test(lambda u: u.is_staff)
def gerenciar_livros(request):
    livros = Livro.objects.all().order_by('titulo')
    total_livros = livros.count()
    livros_disponiveis = sum(1 for livro in livros if livro.esta_disponivel)
    livros_emprestados = total_livros - livros_disponiveis
    
    for livro in livros:
        livro.disponivel = livro.esta_disponivel
    
    context = {
        "livros": livros,
        "total_livros": total_livros,
        "livros_disponiveis": livros_disponiveis,
        "livros_emprestados": livros_emprestados,
    }
    return render(request, "gerenciar_livros.html", context)


@login_required
@user_passes_test(lambda u: u.is_staff)
def cadastro_emprestimo(request):
    if request.method == "POST":
        form = EmprestimoForm(request.POST)
        if form.is_valid():
            emprestimo = form.save(commit=False)
            emprestimo.data = date.today()
            
            if not emprestimo.data_devolucao:
                emprestimo.data_devolucao = date.today() + timedelta(days=15)
            
            emprestimo.save()
            form.save_m2m()
            
            messages.success(request, f'Empréstimo registrado com sucesso!')
            return redirect('gerenciar_emprestimos')
        else:
            messages.error(request, 'Erro ao registrar empréstimo. Verifique os campos.')
    else:
        data_devolucao_padrao = date.today() + timedelta(days=15)
        form = EmprestimoForm(initial={
            'data': date.today(),
            'data_devolucao': data_devolucao_padrao
        })
    
    return render(request, "cadastro_emprestimo.html", {"form": form})

@login_required
@user_passes_test(lambda u: u.is_staff)
def editar_emprestimo(request, id_emprestimo):
    emprestimo = get_object_or_404(Emprestimo, pk=id_emprestimo)
    
    if request.method == 'POST':
        form = EmprestimoForm(request.POST, instance=emprestimo)
        if form.is_valid():
            emprestimo = form.save()
            form.save_m2m()
            messages.success(request, f'Empréstimo atualizado com sucesso!')
            return redirect('gerenciar_emprestimos')
        else:
            messages.error(request, 'Erro ao atualizar empréstimo.')
    else:
        form = EmprestimoForm(instance=emprestimo)
    
    context = {
        'form': form,
        'emprestimo': emprestimo,
    }
    return render(request, 'editar_emprestimo.html', context)

@login_required
@user_passes_test(lambda u: u.is_staff)
def deletar_emprestimo(request, id_emprestimo):
    emprestimo = get_object_or_404(Emprestimo, pk=id_emprestimo)
    
    if request.method == "POST":
        livros = [livro.titulo for livro in emprestimo.livro.all()]
        emprestimo.delete()
        messages.success(request, f'Empréstimo de {", ".join(livros[:2])} removido com sucesso!')
        return redirect("gerenciar_emprestimos")
    
    context = {
        'emprestimo': emprestimo,
        'livros': emprestimo.livro.all(),
    }
    return render(request, "deletar_emprestimo.html", context)

@login_required
@user_passes_test(lambda u: u.is_staff)
def gerenciar_emprestimos(request):
    emprestimos = Emprestimo.objects.all().order_by('-data')
    
    status = request.GET.get('status')
    if status == 'pendente':
        emprestimos = emprestimos.filter(devolvido=False)
    elif status == 'devolvido':
        emprestimos = emprestimos.filter(devolvido=True)
    
    for emp in emprestimos:
        emp.atrasado = emp.esta_atrasado()
        emp.dias_atrasado = emp.dias_de_atraso() if emp.atrasado else 0
    
    total_emprestimos = emprestimos.count()
    emprestimos_devolvidos = emprestimos.filter(devolvido=True).count()
    emprestimos_pendentes = total_emprestimos - emprestimos_devolvidos
    emprestimos_atrasados = sum(1 for emp in emprestimos if emp.atrasado and not emp.devolvido)
    
    context = {
        "emprestimos": emprestimos,
        "total_emprestimos": total_emprestimos,
        "emprestimos_devolvidos": emprestimos_devolvidos,
        "emprestimos_pendentes": emprestimos_pendentes,
        "emprestimos_atrasados": emprestimos_atrasados,
    }
    return render(request, "gerenciar_emprestimos.html", context)

@login_required
@user_passes_test(lambda u: u.is_staff)
def marcar_devolvido(request, id_emprestimo):
    emprestimo = get_object_or_404(Emprestimo, pk=id_emprestimo)
    
    if not emprestimo.devolvido:
        emprestimo.devolvido = True
        emprestimo.save()
        messages.success(request, f'Livro(s) marcado(s) como devolvido(s) com sucesso!')
    else:
        messages.warning(request, 'Este empréstimo já está marcado como devolvido.')
    
    return HttpResponseRedirect(reverse('gerenciar_emprestimos'))

@login_required
@user_passes_test(lambda u: u.is_staff)
def renovar_emprestimo(request, id_emprestimo):
    emprestimo = get_object_or_404(Emprestimo, pk=id_emprestimo)
    
    if request.method == "POST":
        if emprestimo.data_devolucao:
            emprestimo.data_devolucao += timedelta(days=7)
            emprestimo.save()
            messages.success(request, 'Empréstimo renovado por mais 7 dias!')
        else:
            messages.error(request, 'Não foi possível renovar o empréstimo.')
    
    return HttpResponseRedirect(reverse('gerenciar_emprestimos'))


@login_required
def ver_emprestimos(request):
    emprestimos = Emprestimo.objects.filter(usuario=request.user).order_by('-data')
    
    for emp in emprestimos:
        emp.atrasado = emp.esta_atrasado()
        emp.dias_atrasado = emp.dias_de_atraso()
    
    total = emprestimos.count()
    devolvidos = emprestimos.filter(devolvido=True).count()
    pendentes = total - devolvidos
    atrasados = sum(1 for emp in emprestimos if emp.atrasado and not emp.devolvido)
    
    context = {
        "emprestimos": emprestimos,
        "emprestimos_devolvidos": devolvidos,
        "emprestimos_pendentes": pendentes,
        "emprestimos_atrasados": atrasados,
    }
    return render(request, "ver_emprestimos.html", context)

@login_required
def renovar_meu_emprestimo(request, id_emprestimo):
    emprestimo = get_object_or_404(Emprestimo, pk=id_emprestimo, usuario=request.user)
    
    if not emprestimo.devolvido and emprestimo.data_devolucao:
        if not emprestimo.esta_atrasado():
            emprestimo.data_devolucao += timedelta(days=7)
            emprestimo.save()
            messages.success(request, 'Empréstimo renovado por mais 7 dias!')
        else:
            messages.error(request, 'Não é possível renovar um empréstimo atrasado.')
    else:
        messages.error(request, 'Não foi possível renovar este empréstimo.')
    
    return HttpResponseRedirect(reverse('ver_emprestimos'))


@login_required
@user_passes_test(lambda u: u.is_staff)
def gerenciar_usuarios(request):
    usuarios = User.objects.all().order_by('-date_joined')
    total_usuarios = usuarios.count()
    usuarios_ativos = usuarios.filter(is_active=True).count()
    usuarios_staff = usuarios.filter(is_staff=True).count()
    usuarios_superuser = usuarios.filter(is_superuser=True).count()
    usuarios_regulares = total_usuarios - usuarios_staff - usuarios_superuser
    
    context = {
        "usuarios": usuarios,
        "total_usuarios": total_usuarios,
        "usuarios_ativos": usuarios_ativos,
        "usuarios_staff": usuarios_staff,
        "usuarios_superuser": usuarios_superuser,
        "usuarios_regulares": usuarios_regulares,
    }
    return render(request, "gerenciar_usuarios.html", context)

@login_required
@user_passes_test(lambda u: u.is_staff)
def editar_usuario(request, id_usuario):
    usuario = get_object_or_404(User, pk=id_usuario)
    
    if request.method == "POST":
        form = UserEditForm(request.POST, instance=usuario)
        if form.is_valid():
            form.save()
            messages.success(request, f'Usuário {usuario.username} atualizado com sucesso!')
            return redirect('gerenciar_usuarios')
        else:
            messages.error(request, 'Erro ao atualizar usuário.')
    else:
        form = UserEditForm(instance=usuario)
    
    return render(request, "editar_usuario.html", {
        "form": form,
        "usuario": usuario
    })

@login_required
@user_passes_test(lambda u: u.is_staff)
def deletar_usuario(request, id_usuario):
    usuario = get_object_or_404(User, pk=id_usuario)
    
    if request.method == "POST":
        if usuario == request.user:
            messages.error(request, 'Você não pode excluir sua própria conta!')
        else:
            username = usuario.username
            usuario.delete()
            messages.success(request, f'Usuário {username} removido com sucesso!')
        return redirect("gerenciar_usuarios")
    
    return render(request, "deletar_usuario.html", {'usuario': usuario})

@login_required
@user_passes_test(lambda u: u.is_staff)
def toggle_usuario_status(request, id_usuario):
    usuario = get_object_or_404(User, pk=id_usuario)
    
    if usuario != request.user:
        usuario.is_active = not usuario.is_active
        usuario.save()
        status = "ativado" if usuario.is_active else "desativado"
        messages.success(request, f'Usuário {usuario.username} {status} com sucesso!')
    else:
        messages.error(request, 'Você não pode alterar seu próprio status')
    return HttpResponseRedirect(reverse('gerenciar_usuarios'))

@login_required
@user_passes_test(lambda u: u.is_staff)
def promover_usuario(request, id_usuario):
    usuario = get_object_or_404(User, pk=id_usuario)
    
    if usuario != request.user:
        usuario.is_staff = True
        usuario.save()
        messages.success(request, f'Usuário {usuario.username} promovido a administrador!')
    else:
        messages.error(request, 'Ação não permitida.')
    
    return HttpResponseRedirect(reverse('gerenciar_usuarios'))

@login_required
@user_passes_test(lambda u: u.is_staff)
def rebaixar_usuario(request, id_usuario):
    usuario = get_object_or_404(User, pk=id_usuario)
    
    if usuario != request.user:
        usuario.is_staff = False
        usuario.save()
        messages.success(request, f'Usuário {usuario.username} rebaixado a usuário regular.')
    else:
        messages.error(request, 'Você não pode rebaixar a si mesmo!')
    
    return HttpResponseRedirect(reverse('gerenciar_usuarios'))

@login_required
def perfil_usuario(request):
    usuario = request.user
    
    if request.method == "POST":
        form = UserEditForm(request.POST, instance=usuario)
        if form.is_valid():
            form.save()
            messages.success(request, 'Perfil atualizado com sucesso!')
            return redirect('perfil_usuario')
        else:
            messages.error(request, 'Erro ao atualizar perfil.')
    else:
        
        if not usuario.is_staff:
            form = UserEditForm(instance=usuario)
            form.fields.pop('is_staff', None)
            form.fields.pop('is_active', None)
        else:
            form = UserEditForm(instance=usuario)
    
    emprestimos = Emprestimo.objects.filter(usuario=usuario)
    total_emprestimos = emprestimos.count()
    emprestimos_ativos = emprestimos.filter(devolvido=False).count()
    
    return render(request, "perfil_usuario.html", {
        "form": form,
        "total_emprestimos": total_emprestimos,
        "emprestimos_ativos": emprestimos_ativos,
    })


def ajax_mensagens(request):
    messages = get_messages(request)
    return render(request, 'partials/_messages.html', {'messages': messages})
