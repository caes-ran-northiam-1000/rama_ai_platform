class GatewayError(Exception):
    def __init__(self, detail: str, *, category: str = "gateway"):
        super().__init__(detail); self.detail = detail; self.category = category
class PolicyDenied(GatewayError):
    def __init__(self, detail="provider not permitted by policy"):
        super().__init__(detail, category="policy_denied")
class ProviderUnavailable(GatewayError):
    def __init__(self, detail="provider unavailable"):
        super().__init__(detail, category="provider_unavailable")
class UnsupportedCapability(GatewayError):
    def __init__(self, capability: str):
        super().__init__(f"capability not implemented: {capability}",
                         category="unsupported_capability")
