from django.contrib import messages
from django.contrib.auth import get_user_model, login, logout
from django.contrib.auth.decorators import login_not_required
from django.contrib.auth.views import PasswordChangeView
from django.contrib.messages.views import SuccessMessageMixin
from django.shortcuts import redirect, render
from django.urls import reverse_lazy

from ..forms import DeleteProfileForm, ProfileForm, RegisterForm


@login_not_required
def register(request):
    if request.user.is_authenticated:
        return redirect("dashboard")
    form = RegisterForm(request.POST or None)
    if form.is_valid():
        login(request, form.save())
        messages.success(request, "Konto utworzone. Zacznij od dodania rachunku.")
        return redirect("account_new")
    return render(request, "registration/register.html", {"form": form})


def settings(request):
    # Osobna instancja: błędny formularz nie może zmienić danych pokazywanych w nawigacji.
    instance = get_user_model().objects.get(pk=request.user.pk)
    form = ProfileForm(request.POST or None, instance=instance)
    if form.is_valid():
        form.save()
        messages.success(request, "Dane konta zapisane.")
        return redirect("settings")
    return render(request, "finance/settings.html", {"form": form})


class PasswordChange(SuccessMessageMixin, PasswordChangeView):
    template_name = "finance/form.html"
    success_url = reverse_lazy("settings")
    success_message = "Hasło zmienione."
    extra_context = {"title": "Zmień hasło", "submit": "Zmień hasło", "back": reverse_lazy("settings")}


def delete_profile(request):
    form = DeleteProfileForm(request.POST or None, user=request.user)
    if form.is_valid():
        user = request.user
        logout(request)
        user.delete()
        messages.success(request, "Konto i wszystkie przypisane do niego dane zostały usunięte.")
        return redirect("login")
    return render(request, "finance/confirm.html", {
        "title": "Usuń konto", "form": form, "submit": "Usuń konto i dane", "back": reverse_lazy("settings"),
        "text": "Usuniemy trwale Twój profil, rachunki, transakcje, kategorie, budżety, prognozy "
                "i wyniki analiz. Tej operacji nie można cofnąć.",
    })
