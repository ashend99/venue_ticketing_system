# Central observability

Configuration for the one place that watches every tenant. It uses open standards only
(Prometheus metrics, structured JSON logs), so it runs on any host.

* `prometheus.yml` reads `/central/metrics` from the central admin and `/metrics` from each tenant.
* `alerts.yml` raises an alert when a tenant goes silent, is unwell, or has a growing backlog.

Business facts (orders, scans) reach the central admin as signed outbox events. Health travels as
metrics. They stay separate, so a central outage never stops a tenant from selling.
