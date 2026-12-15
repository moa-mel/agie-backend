from django.db import models
class Record(models.Model):
    id=models.CharField(primary_key=True,max_length=64)
    kind=models.CharField(max_length=20,db_index=True)
    data=models.JSONField()
