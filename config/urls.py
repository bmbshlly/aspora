from django.contrib import admin
from django.urls import path

from api.admin_views import RedisItemsView
from api.views import (
    AccountProvisionView,
    BalanceView,
    StartTransactionView,
    TransactionStatusView,
    health,
    item_detail,
    items,
)

urlpatterns = [
    path("admin/redis-items/", admin.site.admin_view(RedisItemsView.as_view()), name="admin-redis-items"),
    path("admin/", admin.site.urls),
    path("health/", health, name="health"),
    path("api/items/", items, name="items"),
    path("api/items/<str:item_id>/", item_detail, name="item-detail"),
    path("api/accounts/", AccountProvisionView.as_view(), name="account-create"),
    path("api/transactions/start/", StartTransactionView.as_view(), name="transaction-start"),
    path("api/transactions/<str:txn_id>/status/", TransactionStatusView.as_view(), name="transaction-status"),
    path("api/accounts/balance/", BalanceView.as_view(), name="account-balance"),
]
