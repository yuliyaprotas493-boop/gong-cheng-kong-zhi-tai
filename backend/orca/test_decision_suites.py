"""Include the original suffix-named suites in test_*.py discovery."""
import unittest


def load_tests(loader, tests, pattern):
    result = unittest.TestSuite()
    for module in ("decision_learning_test", "decision_record_test",
                   "decision_observer_test", "delivery_evidence_test"):
        suite = loader.loadTestsFromName(module)
        if not suite.countTestCases():
            raise RuntimeError("empty suite: " + module)
        result.addTests(suite)
    return result
