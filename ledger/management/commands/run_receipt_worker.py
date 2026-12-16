"""Start one supervised process separately from Django's web server."""
import os
import time
from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError
from django.db import close_old_connections

class Command(BaseCommand):
    help = 'Reconcile Fiber and automatically anchor signed receipts'
    def add_arguments(self, parser):
        parser.add_argument('--interval', type=int, default=15)
        parser.add_argument('--once', action='store_true')
        parser.add_argument('--skip-fiber', action='store_true')
    def handle(self, *args, **opts):
        if opts['interval'] < 5:
            raise CommandError('Interval must be at least five seconds')
        if not all(os.getenv(k) for k in ('CKB_RPC','AGIE_RELAYER_URL','AGIE_RELAYER_TOKEN')):
            raise CommandError('Configure CKB_RPC, AGIE_RELAYER_URL, AGIE_RELAYER_TOKEN')
        while True:
            commands = ['check_ckb_anchors','submit_ckb_anchors']
            if not opts['skip_fiber']:
                commands[0:0] = ['process_managed_payments','reconcile_fiber','reconcile_loan_deposits','process_fiber_transfers']
            for command in commands:
                close_old_connections()
                try:
                    call_command(command)
                except Exception as exc:
                    self.stderr.write(f'{command} failed: {type(exc).__name__}')
                finally:
                    close_old_connections()
            if opts['once']:
                return
            try:
                time.sleep(opts['interval'])
            except KeyboardInterrupt:
                return
