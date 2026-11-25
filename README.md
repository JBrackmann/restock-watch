# Restock watch

Checks every 10 minutes whether two sold-out items are back, and sends a phone alert through ntfy:

- G.H. Bass Larson Weejuns, wine, 8.5 Wide
- Uniqlo Wool Blend Short Coat, black, M

While an item stays in stock it alerts again every 30 minutes. The ntfy topic is stored in the `NTFY_TOPIC` repository secret. A copy of `stock_watch.py` also runs from cron on my PC; both check ntfy's recent messages so they don't send duplicates.
