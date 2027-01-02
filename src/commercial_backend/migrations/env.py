"""Connection, advisory lock and transaction owned by migration_ops."""
from alembic import context

def run():
    connection=context.config.attributes.get("connection")
    if connection is None or connection.dialect.name!="postgresql":
        raise RuntimeError("Use the guarded migration_ops command.")
    context.configure(connection=connection,transactional_ddl=True,transaction_per_migration=False)
    with context.begin_transaction():
        context.run_migrations()
run()
