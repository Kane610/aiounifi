"""Python library to interact with UniFi controller."""

from __future__ import annotations

from functools import cached_property
import logging
from typing import TYPE_CHECKING

from .interfaces.backups import Backups
from .interfaces.clients import Clients
from .interfaces.clients_all import ClientsAll
from .interfaces.connectivity import Connectivity
from .interfaces.console import Console
from .interfaces.devices import Devices
from .interfaces.dpi_restriction_apps import DPIRestrictionApps
from .interfaces.dpi_restriction_groups import DPIRestrictionGroups
from .interfaces.events import EventHandler
from .interfaces.firewall_policies import FirewallPolicies
from .interfaces.firewall_zones import FirewallZones
from .interfaces.messages import MessageHandler
from .interfaces.networks import Networks
from .interfaces.object_oriented_network_configs import ObjectOrientedNetworkConfigs
from .interfaces.outlets import Outlets
from .interfaces.port_forwarding import PortForwarding
from .interfaces.ports import Ports
from .interfaces.sites import Sites
from .interfaces.speedtest import SpeedtestHandler
from .interfaces.system_information import SystemInformationHandler
from .interfaces.traffic_routes import TrafficRoutes
from .interfaces.traffic_rules import TrafficRules
from .interfaces.vouchers import Vouchers
from .interfaces.wlans import Wlans
from .models.configuration import Configuration
from .network.v1.api_client import ApiClient

if TYPE_CHECKING:
    from .models.api import ApiRequest, TypedApiResponse

LOGGER = logging.getLogger(__name__)


class Controller:
    """Control a UniFi controller."""

    def __init__(self, config: Configuration) -> None:
        """Session setup."""
        self.connectivity = Connectivity(config)

        self.messages = MessageHandler(self)
        self.events = EventHandler(self)

        self.backups = Backups(self)
        self.clients = Clients(self)
        self.clients_all = ClientsAll(self)
        self.devices = Devices(self)
        self.dpi_apps = DPIRestrictionApps(self)
        self.dpi_groups = DPIRestrictionGroups(self)
        self.firewall_zones = FirewallZones(self)
        self.firewall_policies = FirewallPolicies(self)
        self.networks = Networks(self)
        self.object_oriented_network_configs = ObjectOrientedNetworkConfigs(self)
        self.outlets = Outlets(self)
        self.port_forwarding = PortForwarding(self)
        self.ports = Ports(self)
        self.sites = Sites(self)
        self.speedtest = SpeedtestHandler(self)
        self.system_information = SystemInformationHandler(self)
        self.traffic_rules = TrafficRules(self)
        self.traffic_routes = TrafficRoutes(self)
        self.vouchers = Vouchers(self)
        self.wlans = Wlans(self)

    @cached_property
    def console(self) -> Console:
        """Client of the UniFi OS console API using `Configuration.api_key`."""
        return Console(self.connectivity.config)

    @cached_property
    def network(self) -> ApiClient:
        """Client of the Network API v1, authenticated with `Configuration.api_key`.

        Independent of `login`; a key alone is enough.
        """
        return ApiClient(self.connectivity.config)

    async def login(self) -> None:
        """Log in to controller."""
        await self.connectivity.check_unifi_os()
        await self.connectivity.login()

    async def request(self, api_request: ApiRequest) -> TypedApiResponse:
        """Make a request to the API, retry login on failure."""
        return await self.connectivity.request(api_request)

    async def start_websocket(self) -> None:
        """Start websocket session."""
        await self.connectivity.websocket(self.messages.new_data)
