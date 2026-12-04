"""Regression: FinalAutonomousEngineer must not forward foreign service keys to the orchestrator."""
import inspect

from brain.development.authoritative_engineering_orchestrator import AuthoritativeEngineeringOrchestrator
from brain.development.final_autonomous_engineer import FinalAutonomousEngineer


def test_persistent_runtime_in_services_no_longer_breaks_construction():
    sentinel = object()
    engineer = FinalAutonomousEngineer(persistent_runtime=sentinel)
    assert isinstance(engineer.orchestrator, AuthoritativeEngineeringOrchestrator)
    # persistent_runtime is still honoured, via the orchestrator's session_runtime parameter
    assert engineer.orchestrator.session_runtime is sentinel


def test_orchestrator_signature_has_no_persistent_runtime_param():
    params = inspect.signature(AuthoritativeEngineeringOrchestrator.__init__).parameters
    assert "persistent_runtime" not in params and "session_runtime" in params
