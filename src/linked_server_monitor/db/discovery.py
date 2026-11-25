"""Linked server discovery module querying sys.servers."""

from __future__ import annotations

import logging
from typing import List

from ..config import LinkedServerInfo
from .connection import DatabaseConnectionManager

logger = logging.getLogger(__name__)

DISCOVERY_QUERY = """
SELECT
    server_id,
    name,
    ISNULL(product, '') AS product,
    ISNULL(provider, '') AS provider,
    ISNULL(data_source, '') AS data_source,
    CAST(is_data_access_enabled AS bit) AS is_data_access_enabled,
    CAST(is_rpc_out_enabled AS bit) AS is_rpc_out_enabled,
    CONVERT(varchar(19), modify_date, 120) AS modify_date
FROM sys.servers
WHERE is_linked = 1
ORDER BY name ASC;
"""


class LinkedServerDiscovery:
    """Retrieves configured linked servers from the central SQL Server instance."""

    def __init__(self, connection_manager: DatabaseConnectionManager) -> None:
        self._conn_manager = connection_manager

    def discover(self) -> List[LinkedServerInfo]:
        """Fetch all linked servers from sys.servers where is_linked = 1."""
        servers: List[LinkedServerInfo] = []
        with self._conn_manager.connection_scope() as conn:
            cursor = conn.cursor()
            cursor.execute(DISCOVERY_QUERY)
            for row in cursor.fetchall():
                servers.append(
                    LinkedServerInfo(
                        server_id=int(row[0]),
                        name=str(row[1]),
                        product=str(row[2] or ""),
                        provider=str(row[3] or ""),
                        data_source=str(row[4] or ""),
                        is_data_access_enabled=bool(row[5]),
                        is_rpc_out_enabled=bool(row[6]),
                        modify_date=str(row[7]) if row[7] else None,
                    )
                )
        logger.info("Discovered %d linked server(s).", len(servers))
        return servers
