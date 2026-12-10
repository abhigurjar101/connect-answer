"""Device usage systems: the local fake (`fake.FakeUsageData`) and one adapter per maker
written against its partner API (`airview.AirViewUsage`, `react_health.ReactHealthUsage`),
each set up per client by a named secret (`partner.maker_secret_name`)."""
