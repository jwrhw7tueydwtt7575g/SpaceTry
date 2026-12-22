"""Verification workspaces are opt-in and independent of personal training data."""


def install(app, product):
    import os

    enabled = os.getenv("SPACEFORGE_ENTERPRISE") == "1"

    @app.get("/api/enterprise/status")
    def status():
        return {"enabled": enabled}

    if not enabled:
        return
    from . import schema, access

    if not product.db.pg:
        with product.db.engine.begin() as c:
            schema.install(c)
    app.include_router(access.router)

    @app.get(access.PREFIX + "/controls")
    def controls():
        import json
        from pathlib import Path

        return json.loads(
            Path(__file__).with_name("controls.json").read_text(encoding="utf-8")
        )

    from . import identity

    app.include_router(identity.router)
    from . import traceability

    app.include_router(traceability.router)
    from . import campaigns

    app.include_router(campaigns.router)
    if not product.cloud:
        app.state.workbench = campaigns.Workbench(product.db)
        app.state.workbench.start()
        app.add_event_handler("shutdown", app.state.workbench.close)
    from . import evidence

    app.include_router(evidence.router)
    from . import lifecycle

    app.include_router(lifecycle.router)
