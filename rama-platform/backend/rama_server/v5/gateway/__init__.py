"""V5 ProviderGateway — policy-enforcing boundary for model providers (WP-04)."""
from .gateway import (ProviderGateway, GatewayRequest, GatewayResult,
                      ModelManagerGatewayAdapter)
from .errors import GatewayError, PolicyDenied, ProviderUnavailable, UnsupportedCapability
__all__ = ["ProviderGateway","GatewayRequest","GatewayResult","GatewayError",
           "PolicyDenied","ProviderUnavailable","UnsupportedCapability"]
