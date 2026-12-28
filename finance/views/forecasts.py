import uuid

from django.contrib import messages
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from ..forms import ForecastForm
from ..models import ForecastRun
from ..services.forecasting import LABELS, NotEnoughData, run_forecast


def index(request):
    form = ForecastForm(request.POST or None, user=request.user)
    if form.is_valid():
        data = form.cleaned_data
        methods = list(LABELS) if data["method"] == "all" else [data["method"]]
        months = int(data["history"]) if data["history"].isdecimal() else None
        try:
            run = run_forecast(request.user, methods, data["horizon"], data["account"], data["category"],
                               months, data["start"], data["end"])
            return redirect(f"{reverse('forecast')}?run={run.pk}")
        except NotEnoughData as error:
            form.add_error(None, str(error))
    runs = ForecastRun.objects.filter(user=request.user).select_related("category", "account")
    run = None
    if request.method == "GET":
        try:
            run = runs.filter(pk=uuid.UUID(request.GET.get("run", ""))).first()
        except ValueError:
            run = runs.first()
    if run:
        form.initial.update({"category": run.category_id, "account": run.account_id, "horizon": run.horizon})
    return render(request, "finance/forecast.html", {
        "form": form, "run": run, "runs": runs[:8], "results": run.results.all() if run else []})


def api_forecast(request, pk):
    run = get_object_or_404(ForecastRun, pk=pk, user=request.user)
    series = {}
    for result in run.results.all():
        entry = series.setdefault(result.method, {"method": result.method, "label": LABELS[result.method],
                                                  "values": {}})
        entry["values"][f"{result.forecast_month:%Y-%m}"] = float(result.predicted_amount)
    return JsonResponse({"currency": run.currency, "history": run.history, "forecasts": list(series.values())})


@require_POST
def delete(request, pk):
    get_object_or_404(ForecastRun, pk=pk, user=request.user).delete()
    messages.success(request, "Prognoza usunięta.")
    return redirect("forecast")
