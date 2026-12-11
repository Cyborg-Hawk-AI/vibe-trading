"""Read-only live market-data ingestion (data class B: continuously collected live observations).

This package observes markets. It has no order-routing, trading, account or
withdrawal capability: it imports nothing from the trading engines, loads no
credentials for public feeds, and its outbound channel only sends subscription
and ping messages allowed by an approved provider policy.
"""
SCHEMA_VERSION = 1
