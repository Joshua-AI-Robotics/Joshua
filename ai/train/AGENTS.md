# Data collection migration

The built-in recording and dataset conversion tools have been retired.
The launcher rejects legacy `MODE_DATA_STORE` and `ai.data_stores` jobs before
launching any nodes. Preserve existing datasets outside the launcher and use
standalone recording tools for new sessions. See the [inference guide](../AGENTS.md)
for the supported model interface.
