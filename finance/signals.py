from django.conf import settings
from django.db.models.signals import post_delete, post_save
from django.dispatch import receiver

from .models import Transaction, TransferGroup
from .services.defaults import create_user_defaults


@receiver(post_save, sender=settings.AUTH_USER_MODEL)
def setup_new_user(sender, instance, created, raw=False, **kwargs):
    if created and not raw:
        create_user_defaults(instance)


@receiver(post_delete, sender=Transaction)
def remove_empty_transfer_group(sender, instance, **kwargs):
    group_id = instance.transfer_group_id
    if group_id and not Transaction.objects.filter(transfer_group_id=group_id).exists():
        TransferGroup.objects.filter(pk=group_id).delete()
