"""Kushagra's rules as data, the end-of-day evaluation over stored bars, and the events they leave.

A rule never places an order. When its condition occurs for a name, the `rules` job stores an
`alert_event` with the rule as it was and every input; suggestions and notifications (main plan
items 21 and 22) are built from those rows.
"""
