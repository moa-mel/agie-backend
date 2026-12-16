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


class FinancialMutex(models.Model):
    """Small testnet ledger: serialize balance-affecting writes on PostgreSQL."""
    key = models.CharField(primary_key=True, max_length=32)
    node_pubkey = models.CharField(max_length=66, blank=True)


class FiberTransfer(models.Model):
    """Durable outbox. Never send an RPC payment from a request transaction."""
    id = models.CharField(primary_key=True, max_length=64)
    kind = models.CharField(max_length=32)
    owner_id = models.CharField(max_length=64)
    source = models.ForeignKey(LedgerAccount, on_delete=models.PROTECT, related_name='outgoing_transfers')
    reserve = models.OneToOneField(LedgerAccount, on_delete=models.PROTECT, related_name='reserved_transfer')
    loan_id = models.CharField(max_length=64, blank=True, db_index=True)
    invoice = models.TextField()
    payment_hash = models.CharField(max_length=66, unique=True)
    payee = models.CharField(max_length=66)
    node_pubkey = models.CharField(max_length=66)
    amount = models.PositiveBigIntegerField()
    max_fee = models.PositiveBigIntegerField()
    actual_fee = models.PositiveBigIntegerField(null=True, blank=True)
    expires_at = models.DateTimeField()
    state = models.CharField(max_length=24, default='queued', db_index=True)
    note = models.CharField(max_length=160, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    dispatched_at = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.CheckConstraint(condition=models.Q(amount__gt=0), name='agie_transfer_positive'),
            models.CheckConstraint(condition=models.Q(state__in=['queued','dispatching','pending','unknown','settled','failed','cancelled']), name='agie_transfer_state'),
            models.CheckConstraint(condition=models.Q(kind__in=['merchant_withdrawal','lender_repayment','loan_disbursement','loan_refund']), name='agie_transfer_kind'),
        ]


class LoanDeposit(models.Model):
    """One independently receiver-verified funding deposit per loan."""
    loan_id = models.CharField(primary_key=True, max_length=64)
    payment_hash = models.CharField(max_length=66, unique=True)
    account = models.OneToOneField(LedgerAccount, on_delete=models.PROTECT)
    amount = models.PositiveBigIntegerField()
    node_pubkey = models.CharField(max_length=66)
    created_at = models.DateTimeField(auto_now_add=True)


class ManagedPayer(models.Model):
    """Separate testnet spending node pinned once, distinct from the receiver."""
    key = models.CharField(primary_key=True, max_length=32)
    pubkey = models.CharField(max_length=66)
    created_at = models.DateTimeField(auto_now_add=True)


class SavedPurchase(models.Model):
    """Private customer shortcut to an existing public receipt; not proof of payment."""
    customer_id = models.CharField(max_length=64)
    sale_id = models.CharField(max_length=64)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['customer_id','sale_id'],name='agie_saved_purchase_unique')]


class ManagedCreditGrant(models.Model):
    reference = models.CharField(primary_key=True,max_length=100)
    owner_id = models.CharField(max_length=64)
    role = models.CharField(max_length=20)
    amount = models.PositiveBigIntegerField()
    node_pubkey = models.CharField(max_length=66)
    created_at = models.DateTimeField(auto_now_add=True)


class ManagedPayment(models.Model):
    """Durable payment claim for *only* an Agie operator-issued sale or deposit."""
    id = models.CharField(primary_key=True,max_length=64)
    owner_id = models.CharField(max_length=64,db_index=True)
    kind = models.CharField(max_length=20)
    target_id = models.CharField(max_length=64)
    source = models.ForeignKey(LedgerAccount,on_delete=models.PROTECT,related_name='managed_sends')
    reserve = models.OneToOneField(LedgerAccount,on_delete=models.PROTECT,related_name='managed_reserve')
    invoice = models.TextField()
    payment_hash = models.CharField(max_length=66,unique=True)
    payer_pubkey = models.CharField(max_length=66)
    payee_pubkey = models.CharField(max_length=66)
    amount = models.PositiveBigIntegerField()
    max_fee = models.PositiveBigIntegerField()
    actual_fee = models.PositiveBigIntegerField(null=True,blank=True)
    expires_at = models.DateTimeField()
    state = models.CharField(max_length=24,default='queued',db_index=True)
    note = models.CharField(max_length=180,blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    dispatched_at = models.DateTimeField(null=True,blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.CheckConstraint(condition=models.Q(amount__gt=0),name='agie_managed_positive'),
            models.CheckConstraint(condition=models.Q(kind__in=['purchase','loan_deposit']),name='agie_managed_kind'),
            models.CheckConstraint(condition=models.Q(state__in=['queued','dispatching','pending','unknown','settled','failed','cancelled']),name='agie_managed_state'),
        ]
