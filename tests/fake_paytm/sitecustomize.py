"""Sends the Paytm Money server process to the local fake. Active only when a test puts
this folder on PYTHONPATH."""

import os

if "FAKE_PAYTM_HTTP" in os.environ:
    from odta.broker.paytm import api, candles

    api.HOST = os.environ["FAKE_PAYTM_HTTP"]
    candles.PriceFeed.__init__.__defaults__ = (os.environ["FAKE_PAYTM_WS"],)
