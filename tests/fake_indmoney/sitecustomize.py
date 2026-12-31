"""Sends the INDmoney server process to the local fake. Active only when a test puts this
folder on PYTHONPATH."""

import os

if "FAKE_INDMONEY" in os.environ:
    from odta.broker.indmoney import api

    api.HOST = os.environ["FAKE_INDMONEY"]
