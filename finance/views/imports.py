from datetime import timedelta

from django.contrib import messages
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from ..forms import ImportConfigForm, ImportUploadForm
from ..models import Account, ImportProfile, ImportSession
from ..services import csv_import
from ..services.csv_import import CsvError

SETTINGS = ["delimiter", "encoding", "decimal_separator", "date_format", "header_row", "column_mapping"]


def _draft(request, pk):
    return get_object_or_404(ImportSession.objects.select_related("account", "account__user"),
                             pk=pk, user=request.user, status="draft")


def index(request):
    """Krok 1: rachunek i plik."""
    if not Account.objects.filter(user=request.user).exists():
        messages.info(request, "Najpierw dodaj rachunek, na który chcesz zaimportować transakcje.")
        return redirect("account_new")
    form = ImportUploadForm(request.POST or None, request.FILES or None, user=request.user)
    if form.is_valid():
        profile = form.cleaned_data["profile"]
        try:
            config = {k: getattr(profile, k) for k in SETTINGS} if profile else csv_import.detect(form.content)
        except CsvError as error:
            form.add_error("file", str(error))
        else:
            # Porzucone importy nie mogą przechowywać danych bez końca.
            ImportSession.objects.filter(user=request.user, status="draft",
                                         created_at__lt=timezone.now() - timedelta(days=1)).delete()
            session = ImportSession.objects.create(
                user=request.user, account=form.cleaned_data["account"], content=form.content,
                filename=form.cleaned_data["file"].name[:255], config=config)
            return redirect("import_configure", pk=session.pk)
    sessions = ImportSession.objects.filter(user=request.user).select_related("account").defer("content")
    return render(request, "finance/import_upload.html", {
        "form": form, "history": sessions.filter(status="done")[:10], "drafts": sessions.filter(status="draft")[:5],
        "profiles": ImportProfile.objects.filter(user=request.user)})


def configure(request, pk):
    """Krok 2: ustawienia odczytu, podgląd i mapowanie kolumn."""
    session = _draft(request, pk)
    content, config, error = bytes(session.content), session.config, ""
    bound = ImportConfigForm(request.POST) if request.method == "POST" else None
    if bound is not None and bound.is_valid():
        old = config
        config = bound.config()
        headers = []
        try:
            headers, _ = csv_import.read_rows(content, config)
            layout = ("delimiter", "encoding", "header_row")
            if any(old[k] != config[k] for k in layout) and set(config["column_mapping"].values()) - set(headers):
                # Zmienił się układ pliku, więc poprzednie mapowanie nie ma już sensu.
                config["column_mapping"] = csv_import.guess_mapping(headers)
        except CsvError as problem:
            error = str(problem)
        session.config = config
        session.save(update_fields=["config"])
        problems = csv_import.mapping_errors(config["column_mapping"], headers) if headers else []
        name = bound.cleaned_data["profile_name"].strip()
        if name and headers and not problems:
            ImportProfile.objects.update_or_create(user=request.user, name=name,
                                                   defaults={k: config[k] for k in SETTINGS})
            messages.success(request, f"Profil „{name}” zapisany.")
        if request.POST.get("action") == "validate" and not error:
            if not problems:
                return redirect("import_review", pk=pk)
            error = " ".join(problems)
        elif name and problems:
            error = "Profil nie został zapisany. " + " ".join(problems)
    headers, rows = [], []
    try:
        headers, rows = csv_import.read_rows(content, config)
    except CsvError as problem:
        error = error or str(problem)
    form = bound if bound is not None and not bound.is_valid() else ImportConfigForm(headers=headers, config=config)
    mapped = {v: csv_import.FIELDS[k][0] for k, v in config["column_mapping"].items()}
    return render(request, "finance/import_configure.html", {
        "session": session, "form": form, "error": error, "total": len(rows),
        "headers": [(h, mapped.get(h, "")) for h in headers],
        "preview": [(line, cells) for line, cells in rows[:8]]})


def review(request, pk):
    """Kroki 3 i 4: wynik walidacji, decyzja o duplikatach i zatwierdzenie."""
    session = _draft(request, pk)
    content = bytes(session.content)
    try:
        if request.method == "POST":
            accepted = {int(v) for v in request.POST.getlist("duplicate") if v.isdecimal() and len(v) < 9}
            session.summary = csv_import.commit(content, session.config, session.account, accepted)
            session.status, session.content = "done", b""
            session.save()
            return redirect("import_result", pk=pk)
        _, rows = csv_import.validate(content, session.config, session.account)
    except CsvError as error:
        messages.error(request, str(error))
        return redirect("import_configure", pk=pk)
    valid = [r for r in rows if not r.errors and not r.duplicate]
    return render(request, "finance/import_review.html", {
        "session": session, "valid": valid, "shown": valid[:100], "total": len(rows),
        "errors": [r for r in rows if r.errors], "duplicates": [r for r in rows if not r.errors and r.duplicate]})


@require_POST
def cancel(request, pk):
    _draft(request, pk).delete()
    messages.success(request, "Import anulowany. Żadna transakcja nie została zapisana.")
    return redirect("import")


def result(request, pk):
    session = get_object_or_404(ImportSession.objects.select_related("account"), pk=pk, user=request.user,
                                status="done")
    return render(request, "finance/import_result.html", {"session": session})


@require_POST
def delete_profile(request, pk):
    profile = get_object_or_404(ImportProfile, pk=pk, user=request.user)
    profile.delete()
    messages.success(request, f"Profil „{profile.name}” usunięty.")
    return redirect("import")
