from django import forms
from django.db import models
from django.contrib.auth.models import AbstractUser
from datetime import date, timedelta
from django.core.exceptions import ValidationError

class Usuario(AbstractUser):
    nome = models.CharField(max_length=100)
    email = models.EmailField(unique=True)
    telefone = models.CharField(max_length=14)

    def __str__(self):
        return self.username

    @property
    def emprestimos_ativos(self):
        """Retorna os empréstimos ativos do usuário"""
        return self.emprestimo_set.filter(devolvido=False)

    @property
    def total_emprestimos(self):
        """Retorna o total de empréstimos do usuário"""
        return self.emprestimo_set.count()

class Editora(models.Model):
    editora = models.CharField(max_length=100)
    
    def __str__(self):
        return self.editora

class Livro(models.Model):
    LIVRE = "LI"
    MAIORES_10 = "10"
    MAIORES_12 = "12"
    MAIORES_14 = "14"
    MAIORES_16 = "16"
    MAIORES_18 = "18"
    CLASSIFICACOES = {
        LIVRE: "Livre",
        MAIORES_10: "10 anos",
        MAIORES_12: "12 anos",
        MAIORES_14: "14 anos",
        MAIORES_16: "16 anos",
        MAIORES_18: "18 anos",
        }
    
    ROMANCE = "RO"
    BIOGRAFIA = "BI"
    TECNICO = "TE"
    FICCAO = "FI"
    FANTASIA = "FA"
    MISTERIO = "MI"
    POESIA = "PO"
    DRAMA = "DR"
    TERROR = "HO"
    AVENTURA = "AD"
    INFANTIL = "CH"
    JOVEM_ADULTO = "YA"
    FICCAO_CIENTIFICA = "SF"
    OUTROS = "OU"

    GENEROS = {
        ROMANCE: "Romance",
        BIOGRAFIA: "Biografia",
        TECNICO: "Técnico",
        FICCAO: "Ficção",
        FANTASIA: "Fantasia",
        MISTERIO: "Mistério",
        POESIA: "Poesia",
        DRAMA: "Drama",
        TERROR: "Terror",
        AVENTURA: "Aventura",
        INFANTIL: "Infantil",
        JOVEM_ADULTO: "Jovem Adulto",
        FICCAO_CIENTIFICA: "Ficção Científica",
        OUTROS: "Outros",
    }
    
    titulo = models.CharField(max_length=150)
    autor = models.CharField(max_length=100)
    capa = models.ImageField(upload_to="livros/capas/", blank=True, null=True)
    editora = models.ManyToManyField(Editora)
    isbn = models.CharField(max_length=13)
    publicacao = models.IntegerField(blank=True, null=True)
    classificacao = models.CharField(max_length=2, choices=CLASSIFICACOES)
    sinopse = models.TextField(max_length=4000, blank=True, null=True)
    quantidade = models.IntegerField(default=1)
    genero = models.CharField(
        max_length=2, 
        choices=GENEROS, 
        blank=True, 
        null=True
    )
    
    def __str__(self):
        return self.titulo
    
    @property
    def esta_disponivel(self):
        """Retorna True quando não há empréstimo ativo vinculado ao livro."""
        emprestimos = Emprestimo.objects.filter(devolvido=False)
        campos = {campo.name for campo in Emprestimo._meta.get_fields()}
        if "livro" in campos:
            emprestimos = emprestimos.filter(livro=self)
        elif "livros" in campos:
            emprestimos = emprestimos.filter(livros=self)
        else:
            return True
        return not emprestimos.exists()
    
    @property
    def disponibilidade(self):
        """Retorna a disponibilidade como string"""
        return "Disponível" if self.esta_disponivel else "Indisponível"
    
    def get_quantidade_disponivel(self):
        """Retorna quantas cópias estão disponíveis"""
        return 1 if self.esta_disponivel else 0
    
    @property
    def editoras_str(self):
        """Retorna as editoras como string separada por vírgulas"""
        return ', '.join([e.editora for e in self.editora.all()])
    
class Emprestimo(models.Model):
    usuario = models.ForeignKey(Usuario, on_delete=models.CASCADE, verbose_name="Usuário")
    livro = models.ForeignKey(Livro, on_delete=models.CASCADE, null=True, blank=True)
    data = models.DateField(auto_now_add=True, verbose_name="Data do Empréstimo")
    data_devolucao = models.DateField(blank=True, null=True, verbose_name="Data Prevista de Devolução")
    devolvido = models.BooleanField(default=False, verbose_name="Devolvido?")
    
    class Meta:
        verbose_name = "Empréstimo"
        verbose_name_plural = "Empréstimos"
        ordering = ['-data'] 

    def __str__(self):
        return f'{self.usuario.username} | {self.livro.titulo} | {self.data}'
    
    def save(self, *args, **kwargs):
        if not self.data_devolucao:
            self.data_devolucao = date.today() + timedelta(days=15)
            
        if not self.pk and not self.livro.esta_disponivel:
            raise forms.ValidationError(f'Não há cópias disponíveis do livro "{self.livro.titulo}" para empréstimo.')

        super().save(*args, **kwargs)
        
    def esta_atrasado(self):
        """Verifica se o empréstimo está atrasado"""
        if self.devolvido:
            return False
        if self.data_devolucao:
            return self.data_devolucao < date.today()
        return False
    
    @property
    def status(self):
        """Retorna o status do empréstimo"""
        if self.devolvido:
            return "Devolvido"
        elif self.esta_atrasado():
            return "Atrasado"
        else:
            return "Pendente"
    
    def dias_de_atraso(self):
        """Retorna o número de dias de atraso"""
        if self.esta_atrasado() and self.data_devolucao:
            return (date.today() - self.data_devolucao).days
        return 0
    
    def renovar(self, dias=7):
        """Renova o empréstimo por mais dias"""
        if not self.devolvido and self.data_devolucao:
            self.data_devolucao += timedelta(days=dias)
            self.save()
            return True
        return False
