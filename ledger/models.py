from django.db import models


class Record(models.Model):
    """Existing legacy data. Kept to preserve merchant, sale, and loan records."""
    id = models.CharField(primary_key=True, max_length=64)
    kind = models.CharField(max_length=20, db_index=True)
    data = models.JSONField()


class LedgerAccount(models.Model):
    owner_type = models.CharField(max_length=20)
    owner_id = models.CharField(max_length=64)
    kind = models.CharField(max_length=20)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['owner_type', 'owner_id', 'kind'], name='agie_account_owner_kind_unique')]


class LedgerEvent(models.Model):
    key = models.CharField(max_length=180, unique=True)
    description = models.CharField(max_length=240, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)


class LedgerPosting(models.Model):
    event = models.ForeignKey(LedgerEvent, on_delete=models.PROTECT, related_name='postings')
    account = models.ForeignKey(LedgerAccount, on_delete=models.PROTECT, related_name='postings')
    delta = models.BigIntegerField()

    class Meta:
        constraints = [models.UniqueConstraint(fields=['event', 'account'], name='agie_posting_event_account_unique')]
        indexes = [models.Index(fields=['account'], name='agie_postin_account_e144bd_idx')]
