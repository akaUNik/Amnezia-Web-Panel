"""Run unittest discovery with fresh state and required browser/JS tooling."""
import os
from pathlib import Path
import shutil
import tempfile
import unittest


def main():
    if not shutil.which('node'):
        raise RuntimeError('Node.js is required for JavaScript regression checks')
    with tempfile.TemporaryDirectory(prefix='panel-ci-tests-') as directory:
        state=Path(directory).resolve()
        (state/'known_hosts').touch()
        os.environ.update(DATA_FILE=str(state/'data.json'),
                          SSH_KNOWN_HOSTS_FILE=str(state/'known_hosts'),
                          TUNNEL_STATE_FILE=str(state/'tunnels.json'),
                          TUNNEL_BIN_DIR=str(state/'bin'),
                          SECRET_KEY='isolated-ci-fixture')
        suite=unittest.defaultTestLoader.discover('tests')
        result=unittest.TextTestRunner(verbosity=2).run(suite)
        # Dedicated Linux jobs run the privileged namespace cases.
        required_skips=[(test,reason) for test,reason in result.skipped
                        if not test.id().endswith('.test_playwright_e2e')
                        and not (test.__class__.__module__ == 'test_public_endpoint_dnat'
                                 and test.__class__.__name__ == 'NamespaceDnatTests'
                                 and not os.environ.get('PUBLIC_FORWARD_LAB_HOST_NETNS'))
                        and not test.id().endswith(
                            'test_rkn_netns_traffic.NetnsTrafficTests.test_packets_are_really_filtered')]
        if required_skips:
            print('Required regression groups skipped:',required_skips)
        raise SystemExit(not result.wasSuccessful() or bool(required_skips))


if __name__=='__main__':
    main()
