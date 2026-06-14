from .vacuum import check_vacuum
from .indexes import check_indexes
from .config import check_config
from .connections import check_connections
from .queries import check_queries
from .replication import check_replication
from .sequences import check_sequences

ALL_CHECKS = {
    "vacuum": check_vacuum,
    "indexes": check_indexes,
    "config": check_config,
    "connections": check_connections,
    "queries": check_queries,
    "replication": check_replication,
    "sequences": check_sequences,
}
