from rama_launchpad_core.core.probes import parse_windows_netstat_listeners


def test_windows_netstat_listener_parser_filters_local_port_and_listening_state():
    output = """
    Proto  Local Address          Foreign Address        State           PID
    TCP    127.0.0.1:8798         0.0.0.0:0              LISTENING       4321
    TCP    [::1]:8798            [::]:0                 LISTENING       4321
    TCP    127.0.0.1:5173         0.0.0.0:0              LISTENING       9000
    TCP    127.0.0.1:8798         127.0.0.1:50000        ESTABLISHED     7777
    """
    assert parse_windows_netstat_listeners(output, 8798) == [4321]


def test_windows_netstat_parser_handles_empty_or_malformed_output():
    assert parse_windows_netstat_listeners("", 8798) == []
    assert parse_windows_netstat_listeners("TCP only", 8798) == []
