from django.contrib.auth import views as auth
from django.urls import path

from .views import accounts, anomalies, budgets, categories, exports, forecasts, imports, reports, transactions, users

urlpatterns = [
    path("", reports.dashboard, name="dashboard"),
    path("analiza/", reports.analysis, name="analysis"),
    path("api/podsumowanie/", reports.api_summary, name="api_summary"),
    path("api/porownanie/", reports.api_compare_months, name="api_compare_months"),
    path("api/budzety/", budgets.api_budgets, name="api_budgets"),
    path("api/prognozy/<uuid:pk>/", forecasts.api_forecast, name="api_forecast"),

    path("logowanie/", auth.LoginView.as_view(redirect_authenticated_user=True), name="login"),
    path("wyloguj/", auth.LogoutView.as_view(), name="logout"),
    path("rejestracja/", users.register, name="register"),
    path("ustawienia/", users.settings, name="settings"),
    path("ustawienia/haslo/", users.PasswordChange.as_view(), name="password_change"),
    path("ustawienia/usun/", users.delete_profile, name="profile_delete"),

    path("transakcje/", transactions.index, name="transactions"),
    path("transakcje/nowa/", transactions.edit, name="transaction_new"),
    path("transakcje/eksport/", exports.transactions, name="transactions_export"),
    path("analiza/eksport/", exports.analysis, name="analysis_export"),
    path("transakcje/reguly/", transactions.reapply, name="transactions_reapply"),
    path("transakcje/<int:pk>/", transactions.detail, name="transaction"),
    path("transakcje/<int:pk>/edytuj/", transactions.edit, name="transaction_edit"),
    path("transakcje/<int:pk>/usun/", transactions.delete, name="transaction_delete"),
    path("transakcje/<int:pk>/kategoria/", transactions.set_category, name="transaction_category"),
    path("transakcje/<int:pk>/transfer/", transactions.mark_transfer, name="transaction_mark_transfer"),
    path("transakcje/<int:pk>/rozlacz/", transactions.unlink_transfer, name="transaction_unlink"),
    path("transfery/", transactions.transfers, name="transfers"),
    path("transfery/decyzja/", transactions.transfer_decision, name="transfer_decision"),

    path("rachunki/", accounts.index, name="accounts"),
    path("rachunki/nowy/", accounts.edit, name="account_new"),
    path("rachunki/<int:pk>/edytuj/", accounts.edit, name="account_edit"),
    path("rachunki/<int:pk>/usun/", accounts.delete, name="account_delete"),

    path("kategorie/", categories.index, name="categories"),
    path("kategorie/nowa/", categories.edit, name="category_new"),
    path("kategorie/<int:pk>/edytuj/", categories.edit, name="category_edit"),
    path("kategorie/<int:pk>/usun/", categories.delete, name="category_delete"),
    path("kategorie/reguly/nowa/", categories.rule_edit, name="rule_new"),
    path("kategorie/reguly/<int:pk>/edytuj/", categories.rule_edit, name="rule_edit"),
    path("kategorie/reguly/<int:pk>/przelacz/", categories.rule_toggle, name="rule_toggle"),
    path("kategorie/reguly/<int:pk>/usun/", categories.rule_delete, name="rule_delete"),

    path("budzety/", budgets.index, name="budgets"),
    path("budzety/nowy/", budgets.edit, name="budget_new"),
    path("budzety/kopiuj/", budgets.copy_previous, name="budget_copy"),
    path("budzety/<int:pk>/edytuj/", budgets.edit, name="budget_edit"),
    path("budzety/<int:pk>/usun/", budgets.delete, name="budget_delete"),

    path("prognozy/", forecasts.index, name="forecast"),
    path("prognozy/<uuid:pk>/usun/", forecasts.delete, name="forecast_delete"),

    path("anomalie/", anomalies.index, name="anomalies"),
    path("anomalie/analizuj/", anomalies.run, name="anomalies_run"),
    path("anomalie/<int:pk>/weryfikuj/", anomalies.review, name="anomaly_review"),

    path("import/", imports.index, name="import"),
    path("import/profil/<int:pk>/usun/", imports.delete_profile, name="import_profile_delete"),
    path("import/<uuid:pk>/", imports.configure, name="import_configure"),
    path("import/<uuid:pk>/weryfikacja/", imports.review, name="import_review"),
    path("import/<uuid:pk>/anuluj/", imports.cancel, name="import_cancel"),
    path("import/<uuid:pk>/wynik/", imports.result, name="import_result"),
]
