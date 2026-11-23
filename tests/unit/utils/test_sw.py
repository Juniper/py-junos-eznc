from __future__ import print_function

import os
import sys

from six import StringIO

try:
    import unittest2 as unittest
except ImportError:
    import unittest

from contextlib import contextmanager
from unittest.mock import MagicMock, call, mock_open, patch

import nose2
from jnpr.junos import Device
from jnpr.junos.exception import RpcError, RpcTimeoutError, SwRollbackError
from jnpr.junos.facts.swver import version_info
from jnpr.junos.utils.sw import SW
from lxml import etree
from ncclient.manager import Manager, make_device_handler
from ncclient.transport import SSHSession

if sys.version < "3":
    builtin_string = "__builtin__"
else:
    builtin_string = "builtins"

__author__ = "Nitin Kumar, Rick Sherman"
__credits__ = "Jeremy Schulman"

facts = {
    "domain": None,
    "hostname": "firefly",
    "ifd_style": "CLASSIC",
    "version_info": version_info("12.1X46-D15.3"),
    "2RE": True,
    "serialnumber": "aaf5fe5f9b88",
    "fqdn": "firefly",
    "virtual": True,
    "switch_style": "NONE",
    "version": "12.1X46-D15.3",
    "HOME": "/cf/var/home/rick",
    "srx_cluster": False,
    "version_RE0": "16.1-20160925.0",
    "version_RE1": "16.1-20160925.0",
    "model": "FIREFLY-PERIMETER",
    "_is_linux": False,
    "junos_info": {
        "re0": {"text": "16.1-20160925.0"},
        "re1": {"text": "16.1-20160925.0"},
    },
    "RE0": {
        "status": "Testing",
        "last_reboot_reason": "Router rebooted after a normal shutdown.",
        "model": "FIREFLY-PERIMETER RE",
        "up_time": "6 hours, 29 minutes, 30 seconds",
    },
    "current_re": ["re0", "master"],
    "vc_capable": False,
    "personality": "SRX_BRANCH",
}


class TestSW(unittest.TestCase):
    @patch("ncclient.manager.connect")
    def setUp(self, mock_connect):
        mock_connect.side_effect = self._mock_manager
        self.dev = Device(
            host="1.1.1.1", user="rick", password="password123", gather_facts=False
        )
        self.dev.open()
        self.dev.facts = facts
        self.sw = self.get_sw()

    @patch("jnpr.junos.Device.execute")
    def get_sw(self, mock_execute):
        mock_execute.side_effect = self._mock_manager
        return SW(self.dev)

    @patch("ncclient.operations.session.CloseSession.request")
    def tearDown(self, mock_session):
        self.dev.close()

    def test_sw_hashfile(self):
        with patch(builtin_string + ".open", mock_open(), create=True):
            import jnpr.junos.utils.sw

            with open("foo") as h:
                h.read.side_effect = ("abc", "a", "")
                jnpr.junos.utils.sw._hashfile(h, MagicMock())
                self.assertEqual(h.read.call_count, 3)

    @patch("jnpr.junos.Device.execute")
    def test_sw_constructor_multi_re(self, mock_execute):
        mock_execute.side_effect = self._mock_manager
        self.sw = SW(self.dev)
        self.assertTrue(self.sw._multi_RE)

    @patch("jnpr.junos.Device.execute")
    def test_sw_constructor_multi_vc(self, mock_execute):
        mock_execute.side_effect = self._mock_manager
        self.sw = SW(self.dev)
        self.assertFalse(self.sw._multi_VC)

    @patch(builtin_string + ".open")
    def test_sw_local_sha256(self, mock_built_open):
        package = "test.tgz"
        self.assertEqual(
            SW.local_checksum(package, algorithm="sha256"),
            "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
        )

    @patch(builtin_string + ".open")
    def test_sw_local_md5(self, mock_built_open):
        package = "test.tgz"
        self.assertEqual(
            self.sw.local_checksum(package, algorithm="md5"),
            "d41d8cd98f00b204e9800998ecf8427e",
        )

    @patch(builtin_string + ".open")
    def test_sw_local_sha1(self, mock_built_open):
        package = "test.tgz"
        self.assertEqual(
            SW.local_checksum(package, algorithm="sha1"),
            "da39a3ee5e6b4b0d3255bfef95601890afd80709",
        )

    def test_sw_local_checksum_unknown_alg(self):
        self.assertRaises(ValueError, SW.local_checksum, "foo.tgz", algorithm="foo")

    def test_sw_progress(self):
        with self.capture(SW.progress, self.dev, "running") as output:
            self.assertEqual("1.1.1.1: running\n", output)

    @patch("jnpr.junos.Device.execute")
    @patch("paramiko.SSHClient")
    @patch("scp.SCPClient.put")
    def test_sw_progress_true(self, scp_put, mock_paramiko, mock_execute):
        mock_execute.side_effect = self._mock_manager
        with self.capture(SW.progress, self.dev, "testing") as output:
            self.sw.install("test.tgz", progress=True, checksum=345, cleanfs=False)
            self.assertEqual("1.1.1.1: testing\n", output)

    @patch("paramiko.SSHClient")
    @patch("scp.SCPClient.put")
    def test_sw_put(self, mock_scp_put, mock_scp):
        package = "test.tgz"
        self.sw.put(package)
        self.assertTrue(call("test.tgz", "/var/tmp") in mock_scp_put.mock_calls)

    @patch("jnpr.junos.utils.sw.FTP")
    def test_sw_put_ftp(self, mock_ftp_put):
        dev = Device(
            host="1.1.1.1",
            user="rick",
            password="password123",
            mode="telnet",
            port=23,
            gather_facts=False,
        )
        dev.facts = facts
        sw = SW(dev)
        sw.put(package="test.tgz")
        self.assertTrue(
            any("('test.tgz', '/var/tmp')" in str(s) for s in mock_ftp_put.mock_calls)
        )

    @patch("jnpr.junos.utils.scp.SCP.__exit__")
    @patch("jnpr.junos.utils.scp.SCP.__init__")
    @patch("jnpr.junos.utils.scp.SCP.__enter__")
    def test_sw_put_progress(self, mock_enter, mock_scp, mock_exit):
        package = "test.tgz"
        mock_scp.side_effect = self._fake_scp
        with self.capture(
            self.sw.put, package, progress=self._my_scp_progress
        ) as output:
            self.assertEqual("test.tgz 100 50\n", output)

    def _fake_scp(self, *args, **kwargs):
        progress = kwargs["progress"]
        progress("test.tgz", 100, 50)

    @patch("jnpr.junos.Device.execute")
    def test_sw_pkgadd(self, mock_execute):
        mock_execute.side_effect = self._mock_manager
        package = "test.tgz"
        self.assertTrue(self.sw.pkgadd(package))

    @patch("jnpr.junos.Device.execute")
    @patch("jnpr.junos.utils.sw.SW.local_md5")
    def test_sw_install_url_in_pkg_set(self, mock_md5, mock_execute):
        mock_md5.return_value = "96a35ab371e1ca10408c3caecdbd8a67"
        mock_execute.side_effect = self._mock_manager
        self.sw.put = MagicMock()
        self.sw._mixed_VC = True
        self.assertTrue(
            self.sw.install(
                pkg_set=["safecopy.tgz", "safecopy.tgz", "ftp://server/path/test.tgz"]
            )
        )

    @patch("jnpr.junos.Device.execute")
    def test_sw_install_via_url(self, mock_execute):
        mock_execute.side_effect = self._mock_manager
        self.assertTrue(self.sw.install(package="ftp://server/path/test.tgz"))

    @patch("jnpr.junos.Device.execute")
    def test_sw_install_single_re_on_multi_re(self, mock_execute):
        mock_execute.side_effect = self._mock_manager
        self.sw._multi_RE = True
        self.assertTrue(self.sw.install("test.tgz", all_re=False, no_copy=True))

    @patch("jnpr.junos.Device.execute")
    def test_sw_install_single_re(self, mock_execute):
        mock_execute.side_effect = self._mock_manager
        self.sw._multi_RE = False
        self.assertTrue(self.sw.install("test.tgz", no_copy=True))

    @patch("jnpr.junos.Device.execute")
    def test_sw_install_srx_branch_cluster(self, mock_execute):
        mock_execute.side_effect = self._mock_manager
        self.sw._multi_RE = False
        self.sw._dev.facts["personality"] = "SRX_BRANCH"
        self.sw._dev.facts["srx_cluster"] = True
        self.assertTrue(self.sw.install("test.tgz", no_copy=True))

    @patch("jnpr.junos.Device.execute")
    def test_sw_install_no_package_result(self, mock_execute):
        mock_execute.side_effect = self._mock_manager
        self.sw._multi_RE = False
        self.assertTrue(self.sw.install("test_no_result.tgz", no_copy=True))

    @patch("jnpr.junos.Device.execute")
    def test_sw_install_nonexistent_mx80_package(self, mock_execute):
        mock_execute.side_effect = self._mock_manager
        self.sw._multi_RE = False
        var_ret = self.sw.install(
            "test_no_mx80_packages.tgz", no_copy=True, validate=False
        )
        self.assertFalse(var_ret[0])

    @patch("jnpr.junos.Device.execute")
    def test_sw_install_issu(self, mock_execute):
        mock_execute.side_effect = self._mock_manager
        package = "test.tgz"
        self.assertTrue(self.sw.install(package, issu=True, no_copy=True))

    @patch("jnpr.junos.Device.execute")
    def test_sw_install_issu_validate_False(self, mock_execute):
        mock_execute.side_effect = self._mock_manager
        package = "test.tgz"
        self.assertTrue(
            self.sw.install(package, issu=True, no_copy=True, validate=False)
        )

    @patch("jnpr.junos.Device.execute")
    def test_sw_install_issu_validate_True(self, mock_execute):
        mock_execute.side_effect = self._mock_manager
        package = "test.tgz"
        self.assertTrue(
            self.sw.install(package, issu=True, no_copy=True, validate=True)
        )

    @patch("jnpr.junos.Device.execute")
    def test_sw_install_nssu(self, mock_execute):
        mock_execute.side_effect = self._mock_manager
        package = "test.tgz"
        self.assertTrue(self.sw.install(package, nssu=True, no_copy=True))

    @patch("jnpr.junos.Device.execute")
    def test_sw_install_nssu_validate_False(self, mock_execute):
        mock_execute.side_effect = self._mock_manager
        package = "test.tgz"
        self.assertTrue(
            self.sw.install(package, nssu=True, no_copy=True, validate=False)
        )

    @patch("jnpr.junos.Device.execute")
    def test_sw_install_nssu_validate_True(self, mock_execute):
        mock_execute.side_effect = self._mock_manager
        package = "test.tgz"
        self.assertTrue(
            self.sw.install(package, nssu=True, no_copy=True, validate=True)
        )

    @patch("jnpr.junos.Device.execute")
    def test_sw_install_issu_nssu_both_error(self, mock_execute):
        mock_execute.side_effect = self._mock_manager
        try:
            self.sw.install("test.tgz", issu=True, nssu=True)
        except TypeError as ex:
            self.assertEqual(
                str(ex), "install function can either take issu or nssu not both"
            )

    @patch("jnpr.junos.Device.execute")
    def test_sw_install_issu_single_re_error(self, mock_execute):
        mock_execute.side_effect = self._mock_manager
        self.sw._multi_RE = False
        try:
            self.sw.install("test.tgz", issu=True)
        except TypeError as ex:
            self.assertEqual(str(ex), "ISSU/NSSU requires Multi RE setup")

    @patch("jnpr.junos.Device.execute")
    def test_sw_install_issu_nssu_single_re_error(self, mock_execute):
        mock_execute.side_effect = self._mock_manager
        package = "test.tgz"
        self.sw._multi_RE = False
        self.assertRaises(TypeError, self.sw.install, package, nssu=True, issu=True)

    @patch("jnpr.junos.Device.execute")
    def test_sw_pkgaddISSU(self, mock_execute):
        mock_execute.side_effect = self._mock_manager
        package = "test.tgz"
        self.assertTrue(self.sw.pkgaddISSU(package))

    @patch("jnpr.junos.Device.execute")
    def test_sw_pkgaddNSSU(self, mock_execute):
        mock_execute.side_effect = self._mock_manager
        package = "test.tgz"
        self.assertTrue(self.sw.pkgaddNSSU(package))

    @patch("jnpr.junos.Device.execute")
    def test_sw_pkgadd_pkg_set(self, mock_execute):
        mock_execute.side_effect = self._mock_manager
        pkg_set = ["abc.tgz", "pqr.tgz"]
        self.sw._mixed_VC = True
        self.sw.pkgadd(pkg_set)
        self.assertEqual(
            [i.text for i in mock_execute.call_args[0][0].findall("set")], pkg_set
        )

    @patch("jnpr.junos.Device.execute")
    def test_sw_validate(self, mock_execute):
        mock_execute.side_effect = self._mock_manager
        self.assertTrue(self.sw.validate("package.tgz"))

    @patch("jnpr.junos.Device.execute")
    def test_sw_validate_nssu(self, mock_execute):
        mock_execute.side_effect = self._mock_manager
        self.sw.log = MagicMock()
        # get_config returns false
        self.assertFalse(self.sw.validate("package.tgz", nssu=True))
        self.sw.log.assert_called_with(
            "Requirement FAILED: GRES is not Enabled in configuration"
        )

    @patch("jnpr.junos.Device.execute")
    def test_sw_validate_issu(self, mock_execute):
        mock_execute.side_effect = self._mock_manager
        self.dev.rpc.get_config = MagicMock()
        self.assertTrue(self.sw.validate("package.tgz", issu=True))

    @patch("jnpr.junos.Device.execute")
    def test_sw_val_issu_request_shell_execute_gres_on(self, mock_execute):
        mock_execute.side_effect = self._mock_manager
        self.dev.rpc.get_config = MagicMock()
        self.dev.rpc.request_shell_execute = MagicMock()
        self.dev.rpc.request_shell_execute.return_value = etree.fromstring(
            """<rpc-reply>
        <output>Graceful switchover: On</output>
        </rpc-reply>"""
        )
        self.assertTrue(self.sw.validate("package.tgz", issu=True))

    @patch("jnpr.junos.Device.execute")
    def test_sw_validate_issu_2re_false(self, mock_execute):
        mock_execute.side_effect = self._mock_manager
        self.dev.facts["2RE"] = False
        self.assertFalse(self.sw.validate("package.tgz", issu=True))
        self.dev.facts["2RE"] = True

    @patch("paramiko.SSHClient")
    @patch("jnpr.junos.utils.start_shell.StartShell.wait_for")
    def test_sw_validate_issu_request_shell_execute(self, mock_ss, mock_ssh):
        self._issu_test_helper()
        with patch("jnpr.junos.utils.start_shell.StartShell.run") as ss:
            ss.return_value = (True, "Graceful switchover: On")
            self.assertTrue(self.sw.validate("package.tgz", issu=True))

    @patch("paramiko.SSHClient")
    @patch("jnpr.junos.utils.start_shell.StartShell.wait_for")
    def test_sw_validate_issu_ss_login_other_re_fail(self, mock_ss, mock_ssh):
        self._issu_test_helper()
        with patch("jnpr.junos.utils.start_shell.StartShell.run") as ss:
            ss.return_value = (False, "Graceful switchover: On")
            self.assertFalse(self.sw.validate("package.tgz", issu=True))
        self.sw.log.assert_called_with(
            'Requirement FAILED: Not able run "show system switchover"'
        )

    @patch("paramiko.SSHClient")
    @patch("jnpr.junos.utils.start_shell.StartShell.wait_for")
    def test_sw_validate_issu_ss_graceful_off(self, mock_ss, mock_ssh):
        self._issu_test_helper()
        with patch("jnpr.junos.utils.start_shell.StartShell.run") as ss:
            ss.return_value = (True, "Graceful switchover: Off")
            self.assertFalse(self.sw.validate("package.tgz", issu=True))
        self.sw.log.assert_called_with(
            "Requirement FAILED: Graceful switchover status is not On"
        )

    def _issu_test_helper(self):
        self.sw.log = MagicMock()
        self.dev.rpc.request_shell_execute = MagicMock()
        self.dev.rpc = MagicMock()
        self.dev.rpc.get_routing_task_replication_state.return_value = self._read_file(
            "get-routing-task-replication-state.xml"
        )
        self.dev.rpc.check_in_service_upgrade.return_value = self._read_file(
            "check-in-service-upgrade.xml"
        )
        self.dev.rpc.request_shell_execute.side_effect = RpcError(rsp="not ok")

    @patch("jnpr.junos.Device.execute")
    def test_sw_validate_issu_stateful_replication_off(self, mock_execute):
        mock_execute.side_effect = self._mock_manager
        self.dev.rpc.get_config = MagicMock()
        self.dev.rpc.get_routing_task_replication_state = MagicMock()
        self.sw.log = MagicMock()
        self.assertFalse(self.sw.validate("package.tgz", issu=True))
        self.sw.log.assert_called_with(
            "Requirement FAILED: Either Stateful Replication is not Enabled "
            "or RE mode\nis not Master"
        )

    @patch("jnpr.junos.Device.execute")
    def test_sw_validate_issu_commit_sync_off(self, mock_execute):
        mock_execute.side_effect = self._mock_manager
        self.dev.rpc.get_config = MagicMock()
        self.dev.rpc.get_config.return_value = etree.fromstring(
            """
        <configuration>
            <chassis>
                <redundancy>
                    <graceful-switchover>
                    </graceful-switchover>
                </redundancy>
            </chassis>
        </configuration>"""
        )
        self.sw.log = MagicMock()
        self.assertFalse(self.sw.validate("package.tgz", issu=True))
        self.sw.log.assert_called_with(
            "Requirement FAILED: commit synchronize is not Enabled in configuration"
        )

    @patch("jnpr.junos.Device.execute")
    def test_sw_validate_issu_nonstop_routing_off(self, mock_execute):
        mock_execute.side_effect = self._mock_manager
        self.dev.rpc.get_config = MagicMock()
        self.dev.rpc.get_config.side_effect = iter(
            [
                etree.fromstring(
                    """
        <configuration>
            <chassis>
                <redundancy>
                    <graceful-switchover>
                    </graceful-switchover>
                </redundancy>
            </chassis>
        </configuration>"""
                ),
                etree.fromstring(
                    """
        <configuration>
            <system>
                <commit>
                    <synchronize/>
                </commit>
            </system>
        </configuration>"""
                ),
                etree.fromstring(
                    """<configuration>
        <routing-options></routing-options>
        </configuration>"""
                ),
            ]
        )
        self.sw.log = MagicMock()
        self.assertFalse(self.sw.validate("package.tgz", issu=True))
        self.sw.log.assert_called_with(
            "Requirement FAILED: NSR is not Enabled in configuration"
        )

    @patch("jnpr.junos.Device.execute")
    def test_sw_validate_issu_validation_succeeded(self, mock_execute):
        rpc_reply = """<rpc-reply><output>mgd: commit complete
                        Validation succeeded
                        </output>
                        <package-result>1</package-result>
                        </rpc-reply>"""
        mock_execute.side_effect = etree.fromstring(rpc_reply)
        package = "package.tgz"
        self.assertFalse(self.sw.validate(package, issu=True))

    # -------------------------------------------------------------------------
    # validate with satellite tests
    # -------------------------------------------------------------------------

    @patch("jnpr.junos.utils.sw.SW._check_satellite_alive")
    @patch("jnpr.junos.Device.execute")
    def test_sw_validate_with_satellite_name(self, mock_execute, mock_sat_check):
        mock_execute.side_effect = self._mock_manager
        mock_sat_check.return_value = ["sat1"]
        self.sw.validate("package.tgz", satellite_name="sat1")
        rpc = etree.tostring(mock_execute.call_args[0][0]).decode("utf-8")
        self.assertIn("<device-list>sat1</device-list>", rpc)

    @patch("jnpr.junos.utils.sw.SW._check_satellite_alive")
    @patch("jnpr.junos.Device.execute")
    def test_sw_validate_with_satellite_name_list(self, mock_execute, mock_sat_check):
        mock_execute.side_effect = self._mock_manager
        mock_sat_check.return_value = ["sat1", "sat2"]
        self.sw.validate("package.tgz", satellite_name=["sat1", "sat2"])
        rpc = etree.tostring(mock_execute.call_args[0][0]).decode("utf-8")
        self.assertIn("<device-list>sat1</device-list>", rpc)
        self.assertIn("<device-list>sat2</device-list>", rpc)

    @patch("jnpr.junos.utils.sw.SW._check_satellite_alive")
    def test_sw_validate_satellite_none_alive(self, mock_sat_check):
        mock_sat_check.return_value = []
        self.assertFalse(self.sw.validate("package.tgz", satellite_name="sat_down"))

    @patch("jnpr.junos.utils.sw.SW._check_satellite_alive")
    def test_sw_validate_satellite_rpc_error(self, mock_sat_check):
        mock_sat_check.side_effect = RpcError(rsp=etree.XML("<rpc-error/>"))
        self.assertRaises(
            RpcError,
            self.sw.validate,
            "package.tgz",
            satellite_name="sat1",
        )

    @patch("jnpr.junos.Device.execute")
    def test_sw_validate_no_package_result(self, mock_execute):
        rpc_reply = """<rpc-reply>
                        <output>Validation succeeded</output>
                        </rpc-reply>"""
        mock_execute.side_effect = etree.fromstring(rpc_reply)
        self.assertTrue(self.sw.validate("package.tgz"))

    @patch("jnpr.junos.Device.execute")
    def test_sw_validate_satellite_nested_error(self, mock_execute):
        rpc_reply = """<rpc-reply>
                        <satellite-device-information>
                        <satellite-device>
                        <satellite-mgmt-ip>satellite_two</satellite-mgmt-ip>
                        <output>ERROR: Another package installation in progress</output>
                        <package-result>1</package-result>
                        </satellite-device>
                        </satellite-device-information>
                        </rpc-reply>"""
        mock_execute.side_effect = etree.fromstring(rpc_reply)
        self.assertFalse(self.sw.validate("package.tgz"))

    @patch("jnpr.junos.Device.execute")
    def test_sw_validate_satellite_nested_success(self, mock_execute):
        rpc_reply = """<rpc-reply>
                        <satellite-device-information>
                        <satellite-device>
                        <satellite-mgmt-ip>satellite_two</satellite-mgmt-ip>
                        <output>Validation succeeded</output>
                        <package-result>0</package-result>
                        </satellite-device>
                        </satellite-device-information>
                        </rpc-reply>"""
        mock_execute.side_effect = etree.fromstring(rpc_reply)
        self.assertTrue(self.sw.validate("package.tgz"))

    @patch("jnpr.junos.Device.execute")
    def test_sw_validate_no_package_result_error(self, mock_execute):
        rpc_reply = """<rpc-reply>
                        <output>ERROR: package: /var/tmp/nonexistent.tgz is not found or empty</output>
                        </rpc-reply>"""
        mock_execute.side_effect = etree.fromstring(rpc_reply)
        self.assertFalse(self.sw.validate("package.tgz"))

    @patch("jnpr.junos.Device.execute")
    def test_sw_remote_checksum_not_found(self, mock_execute):
        xml = """<rpc-error>
        <error-severity>error</error-severity>
        <error-message>
        md5: /var/tmp/123: No such file or directory
        </error-message>
        </rpc-error>"""
        mock_execute.side_effect = RpcError(rsp=etree.fromstring(xml))
        package = "test.tgz"
        self.assertEqual(self.sw.remote_checksum(package), None)

    @patch("jnpr.junos.Device.execute")
    def test_sw_remote_checksum_not_rpc_error(self, mock_execute):
        xml = """<rpc-error>
        <error-severity>error</error-severity>
        <error-message>
        something else!
        </error-message>
        </rpc-error>"""
        mock_execute.side_effect = RpcError(rsp=etree.fromstring(xml))
        package = "test.tgz"
        with self.assertRaises(RpcError):
            self.sw.remote_checksum(package)

    @patch("jnpr.junos.Device.execute")
    def test_sw_remote_checksum_md5(self, mock_execute):
        xml = """<rpc-reply>
                     <checksum-information>
                         <file-checksum>
                             <computation-method>MD5</computation-method>
                             <input-file>/var/tmp/foo.tgz</input-file>
                             <checksum>8a04cfc475e21507be5145bc0e82ce09</checksum>
                         </file-checksum>
                     </checksum-information>
                 </rpc-reply>"""
        mock_execute.side_effect = etree.fromstring(xml)
        package = "foo.tgz"
        self.assertEqual(
            self.sw.remote_checksum(package), "8a04cfc475e21507be5145bc0e82ce09"
        )

    @patch("jnpr.junos.Device.execute")
    def test_sw_remote_checksum_sha1(self, mock_execute):
        xml = """
 <rpc-reply>
     <checksum-information>
         <file-checksum>
             <computation-method>SHA1</computation-method>
             <input-file>/var/tmp/foo.tgz</input-file>
             <checksum>33c12913e81599452270ee849511e2e7578db00c</checksum>
         </file-checksum>
     </checksum-information>
 </rpc-reply>"""
        mock_execute.side_effect = etree.fromstring(xml)
        package = "foo.tgz"
        self.assertEqual(
            self.sw.remote_checksum(package, algorithm="sha1"),
            "33c12913e81599452270ee849511e2e7578db00c",
        )

    @patch("jnpr.junos.Device.execute")
    def test_sw_remote_checksum_sha256(self, mock_execute):
        xml = """
 <rpc-reply>
     <checksum-information>
         <file-checksum>
             <computation-method>SHA256</computation-method>
             <input-file>/var/tmp/foo.tgz</input-file>
             <checksum>27bccf64babe4ea6687d3461e6d724d165aa140933e77b582af615dad4f02170</checksum>
         </file-checksum>
     </checksum-information>
 </rpc-reply>"""
        mock_execute.side_effect = etree.fromstring(xml)
        package = "foo.tgz"
        self.assertEqual(
            self.sw.remote_checksum(package, algorithm="sha256"),
            "27bccf64babe4ea6687d3461e6d724d165aa140933e77b582af615dad4f02170",
        )

    def test_sw_remote_checksum_unknown_alg(self):
        self.assertRaises(
            ValueError, self.sw.remote_checksum, "foo.tgz", algorithm="foo"
        )

    @patch("jnpr.junos.Device.execute")
    def test_sw_safe_copy(self, mock_execute):
        mock_execute.side_effect = self._mock_manager
        package = "safecopy.tgz"
        self.sw.put = MagicMock()
        with patch("jnpr.junos.utils.sw.SW.local_md5"):
            self.assertTrue(
                self.sw.safe_copy(
                    package,
                    progress=self._myprogress,
                    cleanfs=True,
                    checksum="96a35ab371e1ca10408c3caecdbd8a67",
                )
            )

    @patch("jnpr.junos.Device.execute")
    @patch("jnpr.junos.utils.sw.SW.local_checksum")
    def test_sw_safe_copy_missing_local_file(self, mock_checksum, mock_execute):
        mock_execute.side_effect = self._mock_manager
        mock_checksum.side_effect = IOError()
        package = "foo.tgz"
        self.assertFalse(
            self.sw.safe_copy(package, progress=self._myprogress, cleanfs=True)
        )

    @patch("jnpr.junos.Device.execute")
    def test_sw_safe_copy_cleanfs_fail(self, mock_execute):
        mock_execute.side_effect = RpcError()
        package = "foo.tgz"
        self.assertFalse(
            self.sw.safe_copy(
                package,
                progress=self._myprogress,
                cleanfs=True,
                checksum="96a35ab371e1ca10408c3caecdbd8a67",
            )
        )

    @patch("jnpr.junos.Device.execute")
    def test_sw_safe_copy_return_false(self, mock_execute):
        # not passing checksum value, will get random from magicmock
        mock_execute.side_effect = self._mock_manager
        package = "safecopy.tgz"
        self.sw.put = MagicMock()
        with patch("jnpr.junos.utils.sw.SW.local_md5"):
            self.assertFalse(
                self.sw.safe_copy(package, progress=self._myprogress, cleanfs=True)
            )

    @patch("jnpr.junos.Device.execute")
    def test_sw_safe_copy_checksum_none(self, mock_execute):
        mock_execute.side_effect = self._mock_manager
        package = "safecopy.tgz"
        self.sw.put = MagicMock()
        with patch(
            "jnpr.junos.utils.sw.SW.local_md5",
            MagicMock(return_value="96a35ab371e1ca10408c3caecdbd8a67"),
        ):
            self.assertTrue(
                self.sw.safe_copy(package, progress=self._myprogress, cleanfs=True)
            )

    @patch("jnpr.junos.Device.execute")
    def test_sw_safe_install(self, mock_execute):
        mock_execute.side_effect = self._mock_manager
        package = "install.tgz"
        self.sw.put = MagicMock()
        with patch(
            "jnpr.junos.utils.sw.SW.local_md5",
            MagicMock(return_value="96a35ab371e1ca10408c3caecdbd8a67"),
        ):
            self.assertTrue(
                self.sw.install(package, progress=self._myprogress, cleanfs=True)
            )

    @patch("jnpr.junos.utils.sw.SW.safe_copy")
    def test_sw_safe_install_copy_fail(self, mock_copy):
        mock_copy.return_value = False
        output = self.sw.install("file")
        self.assertFalse(output[0])

    @patch("jnpr.junos.utils.sw.SW.validate")
    def test_sw_install_validate(self, mock_validate):
        mock_validate.return_value = False
        output = self.sw.install("file", validate=True, no_copy=True)
        self.assertFalse(output[0])

    @patch(builtin_string + ".print")
    @patch("jnpr.junos.utils.sw.SW.pkgadd")
    def test_sw_install_multi_mx(self, mock_pkgadd, mock_print):
        mock_pkgadd.return_value = True, "msg"
        self.sw._multi_RE = True
        self.sw._multi_MX = True
        self.assertTrue(
            self.sw.install("file", no_copy=True, progress=True, validate=False)[0]
        )

    @patch(builtin_string + ".print")
    @patch("jnpr.junos.utils.sw.SW.pkgadd")
    def test_sw_install_multi_mx_msg_check(self, mock_pkgadd, mock_print):
        # mock_pkgadd.return_value = True
        mock_pkgadd.side_effect = [(True, "re0"), (True, "re1")]
        self.sw._multi_RE = True
        self.sw._multi_MX = True
        bool_ret, msg = self.sw.install(
            "file", no_copy=True, progress=True, validate=False
        )
        self.assertEqual(msg, "re0\nre1")
        self.assertTrue(bool_ret)

    @patch(builtin_string + ".print")
    @patch("jnpr.junos.utils.sw.SW.pkgadd")
    def test_sw_install_multi_mx_msg_check_failure(self, mock_pkgadd, mock_print):
        # mock_pkgadd.return_value = True
        mock_pkgadd.side_effect = [(True, "re0"), (False, "re1 install failed")]
        self.sw._multi_RE = True
        self.sw._multi_MX = True
        bool_ret, msg = self.sw.install(
            "file", no_copy=True, progress=True, validate=False
        )
        self.assertEqual(msg, "re0\nre1 install failed")
        self.assertFalse(bool_ret)

    @patch("jnpr.junos.utils.sw.SW.pkgadd")
    def test_sw_install_multi_vc(self, mock_pkgadd):
        mock_pkgadd.return_value = True, "msg"
        self.sw._multi_RE = True
        self.sw._multi_VC = True
        self.sw._RE_list = ("version_RE0", "version_RE1")
        self.assertTrue(self.sw.install("file", no_copy=True, validate=False)[0])

    @patch("jnpr.junos.utils.sw.SW.pkgadd")
    def test_sw_install_multi_vc_member_id(self, mock_pkgadd):
        mock_pkgadd.return_value = True, "msg"
        self.dev.facts["vc_master"] = "0"
        self.sw._multi_RE = True
        self.sw._multi_VC = True
        self.sw._RE_list = ("version_RE0", "version_RE1")
        self.assertTrue(
            self.sw.install("file", member_id=["1"], no_copy=True, validate=False)[0]
        )

    @patch("jnpr.junos.utils.sw.SW.pkgadd")
    def test_sw_install_multi_vc_multiple_member_id(self, mock_pkgadd):
        mock_pkgadd.return_value = True, "msg"
        self.dev.facts["vc_master"] = "0"
        self.sw._multi_RE = False
        self.sw._multi_VC_nsync = True
        self.sw._RE_list = ("version_RE0", "version_RE1")
        self.assertTrue(
            self.sw.install("file", member_id=["0", "1"], no_copy=True, validate=False)[
                0
            ]
        )

    @patch("jnpr.junos.utils.sw.SW.pkgadd")
    def test_sw_install_mixed_vc(self, mock_pkgadd):
        mock_pkgadd.return_value = True
        self.dev.facts["vc_master"] = "0"
        self.sw._mixed_VC = True
        self.sw._RE_list = ("version_RE0", "version_RE1")
        self.assertTrue(self.sw.install(pkg_set=["abc.tgz", "pqr.tgz"], no_copy=True))

    @patch("jnpr.junos.utils.sw.SW.pkgadd")
    def test_sw_install_multi_vc_mode_disabled(self, mock_pkgadd):
        mock_pkgadd.return_value = True, "msg"
        self.dev._facts = {
            "2RE": True,
            "domain": None,
            "RE1": {"status": "OK", "model": "RE-EX8208", "mastership_state": "backup"},
            "ifd_style": "SWITCH",
            "version_RE1": "12.3R7.7",
            "version_RE0": "12.3",
            "serialnumber": "XXXXXX",
            "fqdn": "XXXXXX",
            "RE0": {"status": "OK", "model": "RE-EX8208", "mastership_state": "master"},
            "switch_style": "VLAN",
            "version": "12.3R5-S3.1",
            "master": "RE0",
            "hostname": "XXXXXX",
            "HOME": "/var/home/sn",
            "vc_mode": "Disabled",
            "model": "EX8208",
            "vc_capable": True,
            "personality": "SWITCH",
        }
        sw = self.get_sw()
        sw.install(package="abc.tgz", no_copy=True, validate=False)
        self.assertFalse(sw._multi_VC)
        calls = [
            call("/var/tmp/abc.tgz", dev_timeout=1800, vmhost=False, re0=True),
            call("/var/tmp/abc.tgz", dev_timeout=1800, re1=True, vmhost=False),
        ]
        mock_pkgadd.assert_has_calls(calls)

    @patch("jnpr.junos.utils.sw.SW.pkgadd")
    def test_sw_install_mixed_vc_with_copy(self, mock_pkgadd):
        mock_pkgadd.return_value = True
        self.sw._mixed_VC = True
        self.sw.put = MagicMock()
        self.sw.remote_checksum = MagicMock(
            return_value="d41d8cd98f00b204e9800998ecf8427e"
        )
        self.sw._RE_list = ("version_RE0", "version_RE1")
        with patch(
            "jnpr.junos.utils.sw.SW.local_md5",
            MagicMock(return_value="d41d8cd98f00b204e9800998ecf8427e"),
        ):
            self.assertTrue(
                self.sw.install(pkg_set=["install.tgz", "install.tgz"], cleanfs=False)
            )

    @patch("jnpr.junos.utils.sw.SW.pkgadd")
    def test_sw_install_mixed_vc_safe_copy_false(self, mock_pkgadd):
        mock_pkgadd.return_value = True
        self.sw._mixed_VC = True
        self.sw.safe_copy = MagicMock(return_value=False)
        self.sw.remote_checksum = MagicMock(
            return_value="d41d8cd98f00b204e9800998ecf8427e"
        )
        self.sw._RE_list = ("version_RE0", "version_RE1")
        with patch(
            "jnpr.junos.utils.sw.SW.local_md5",
            MagicMock(return_value="d41d8cd98f00b204e9800998ecf8427e"),
        ):
            output = self.sw.install(
                pkg_set=["install.tgz", "install.tgz"], cleanfs=False
            )
            self.assertFalse(output[0])

    @patch("jnpr.junos.utils.sw.SW.pkgadd")
    def test_sw_install_mixed_vc_ValueError(self, mock_pkgadd):
        mock_pkgadd.return_value = True
        self.sw._mixed_VC = True
        self.sw.remote_checksum = MagicMock(
            return_value="d41d8cd98f00b204e9800998ecf8427e"
        )
        self.sw._RE_list = ("version_RE0", "version_RE1")
        with patch(
            "jnpr.junos.utils.sw.SW.local_md5",
            MagicMock(return_value="d41d8cd98f00b204e9800998ecf8427e"),
        ):
            self.assertRaises(
                ValueError, self.sw.install, pkg_set="install.tgz", cleanfs=False
            )

    @patch("jnpr.junos.utils.sw.SW.pkgadd")
    def test_sw_install_mixed_vc_TypeError(self, mock_pkgadd):
        self.assertRaises(TypeError, self.sw.install, cleanfs=False)

    @patch("jnpr.junos.Device.execute")
    def test_sw_install_vmhost(self, mock_execute):
        mock_execute.side_effect = self._mock_manager
        package = "test.tgz"
        self.assertTrue(self.sw.install(package, no_copy=True, vmhost=True))

    @patch("jnpr.junos.Device.execute")
    def test_sw_install_kwargs_force_host(self, mock_execute):
        self.sw.install("file", no_copy=True, force_host=True, validate=False)
        rpc = [
            "<request-package-add><force-host/><re1/><package-name>/var/tmp/file</package-name></request-package-add>",
            "<request-package-add><package-name>/var/tmp/file</package-name><force-host/><re1/></request-package-add>",
            "<request-package-add><package-name>/var/tmp/file</package-name><re1/><force-host/></request-package-add>",
            "<request-package-add><force-host/><package-name>/var/tmp/file</package-name><re1/></request-package-add>",
            "<request-package-add><force-host/><re1/><package-name>/var/tmp/file</package-name></request-package-add>",
            "<request-package-add><re1/><package-name>/var/tmp/file</package-name><force-host/></request-package-add>",
            "<request-package-add><package-name>/var/tmp/file</package-name><force-host/><re1/></request-package-add>",
            "<request-package-add><force-host/><package-name>/var/tmp/file</package-name><re1/></request-package-add>",
            "<request-package-add><re1/><package-name>/var/tmp/file</package-name><force-host/></request-package-add>",
            "<request-package-add><re1/><force-host/><package-name>/var/tmp/file</package-name></request-package-add>",
            "<request-package-add><re1/><package-name>/var/tmp/file</package-name><force-host/></request-package-add>",
            "<request-package-add><re1/><force-host/><package-name>/var/tmp/file</package-name></request-package-add>",
            "<request-package-add><force-host/><re1/><package-name>/var/tmp/file</package-name></request-package-add>",
            "<request-package-add><package-name>/var/tmp/file</package-name><force-host/><re1/></request-package-add>",
            "<request-package-add><re1/><force-host/><package-name>/var/tmp/file</package-name></request-package-add>",
            "<request-package-add><package-name>/var/tmp/file</package-name><force-host/><re1/></request-package-add>",
            "<request-package-add><force-host/><package-name>/var/tmp/file</package-name><re1/></request-package-add>",
            "<request-package-add><force-host/><package-name>/var/tmp/file</package-name></request-package-add>",
            "<request-package-add><force-host/><package-name>/var/tmp/file</package-name></request-package-add>",
            "<request-package-add><package-name>/var/tmp/file</package-name><force-host/></request-package-add>",
            "<request-package-add><force-host/><package-name>/var/tmp/file</package-name></request-package-add>",
            "<request-package-add><package-name>/var/tmp/file</package-name><force-host/></request-package-add>",
            "<request-package-add><package-name>/var/tmp/file</package-name><force-host/></request-package-add>",
            "<request-package-add><package-name>/var/tmp/file</package-name><re1/><force-host/></request-package-add>",
            "<request-package-add><package-name>/var/tmp/file</package-name><re1/><force-host/></request-package-add>",
            "<request-package-add><force-host/><package-name>/var/tmp/file</package-name><re1/></request-package-add>",
            "<request-package-add><re1/><package-name>/var/tmp/file</package-name><force-host/></request-package-add>",
            "<request-package-add><package-name>/var/tmp/file</package-name><re1/><force-host/></request-package-add>",
            "<request-package-add><re1/><force-host/><package-name>/var/tmp/file</package-name></request-package-add>",
            "<request-package-add><force-host/><re1/><package-name>/var/tmp/file</package-name></request-package-add>",
        ]
        self.assertTrue(
            etree.tostring(mock_execute.call_args[0][0]).decode("utf-8") in rpc
        )

    @patch("jnpr.junos.Device.execute")
    def test_sw_install_with_unlink(self, mock_execute):
        """install(unlink=True) must add <unlink/> to the request-package-add RPC."""
        self.sw.install("file", no_copy=True, unlink=True)
        rpc = etree.tostring(mock_execute.call_args[0][0]).decode("utf-8")
        self.assertIn("<unlink/>", rpc)

    @patch("jnpr.junos.Device.execute")
    def test_sw_install_without_unlink(self, mock_execute):
        """install() default (unlink=False) must not add <unlink/> to the RPC."""
        self.sw.install("file", no_copy=True)
        rpc = etree.tostring(mock_execute.call_args[0][0]).decode("utf-8")
        self.assertNotIn("<unlink/>", rpc)

    @patch("jnpr.junos.Device.execute")
    def test_sw_install_with_routing_instance(self, mock_execute):
        self.sw.install(
            "file", no_copy=True, routing_instance="mgmt_junos", validate=False
        )
        rpc = etree.tostring(mock_execute.call_args[0][0]).decode("utf-8")
        self.assertTrue("<routing-instance>mgmt_junos</routing-instance>" in rpc)

    @patch("jnpr.junos.utils.sw.SW._check_satellite_alive")
    @patch("jnpr.junos.Device.execute")
    def test_sw_install_with_satellite_name(self, mock_execute, mock_sat_check):
        mock_sat_check.return_value = ["sat1"]
        self.sw.install("file", no_copy=True, satellite_name="sat1")
        rpc = etree.tostring(mock_execute.call_args[0][0]).decode("utf-8")
        self.assertTrue("<device-list>sat1</device-list>" in rpc)

    @patch("jnpr.junos.utils.sw.SW._check_satellite_alive")
    @patch("jnpr.junos.Device.execute")
    def test_sw_install_with_satellite_name_list(self, mock_execute, mock_sat_check):
        mock_sat_check.return_value = ["sat1", "sat2"]
        mock_execute.side_effect = self._mock_manager
        self.dev.facts["satellites_info"] = {
            "sat1": {"2RE": False, "vc_capable": False},
            "sat2": {"2RE": False, "vc_capable": False},
        }
        self.sw.install("file", no_copy=True, satellite_name=["sat1", "sat2"])
        # New behavior: each satellite gets its own pkgadd call
        # Verify both satellites were addressed via execute calls
        all_rpcs = "".join(
            etree.tostring(c[0][0]).decode("utf-8")
            for c in mock_execute.call_args_list
            if c[0]
        )
        self.assertIn("<device-list>sat1</device-list>", all_rpcs)
        self.assertIn("<device-list>sat2</device-list>", all_rpcs)

    @patch("jnpr.junos.Device.execute")
    def test_sw_install_issu_with_routing_instance(self, mock_execute):
        self.sw.install(
            "file",
            no_copy=True,
            issu=True,
            routing_instance="mgmt_junos",
            validate=False,
        )
        rpc = etree.tostring(mock_execute.call_args[0][0]).decode("utf-8")
        self.assertTrue("<routing-instance>mgmt_junos</routing-instance>" in rpc)

    @patch("jnpr.junos.utils.sw.SW._check_satellite_alive")
    @patch("jnpr.junos.Device.execute")
    def test_sw_install_nssu_with_satellite_name(self, mock_execute, mock_sat_check):
        mock_sat_check.return_value = ["sat1"]
        self.sw.install("file", no_copy=True, nssu=True, satellite_name="sat1")
        rpc = etree.tostring(mock_execute.call_args[0][0]).decode("utf-8")
        self.assertTrue("<device-list>sat1</device-list>" in rpc)

    @patch("jnpr.junos.Device.execute")
    def test_sw_rollback(self, mock_execute):
        rsp = (
            "<rpc-reply><output>junos-vsrx-12.1X46-D30.2-domestic will "
            "become active at next reboot</output></rpc-reply>"
        )
        mock_execute.side_effect = etree.XML(rsp)
        msg = "junos-vsrx-12.1X46-D30.2-domestic will become active at next reboot"
        self.assertEqual(self.sw.rollback(), msg)

    @patch("jnpr.junos.Device.execute")
    def test_sw_rollback_multi(self, mock_execute):
        mock_execute.side_effect = self._mock_manager
        msg = {
            "fpc1": "Junos version 'D10.2' will become active at next reboot",
            "fpc0": 'JUNOS version "D10.2" will become active at next reboot',
        }
        self.assertEqual(eval(self.sw.rollback()), msg)

    @patch("jnpr.junos.Device.execute")
    @unittest.skipIf(sys.platform == "win32", "will work for windows in coming days")
    def test_sw_rollback_multi_exception(self, mock_execute):
        fname = "request-package-rollback-multi-error.xml"
        mock_execute.side_effect = self._read_file(fname)
        self.assertRaises(SwRollbackError, self.sw.rollback)

    @patch("jnpr.junos.Device.execute")
    def test_sw_rollback_exception(self, mock_execute):
        rsp = (
            "<rpc-reply><output>WARNING: Cannot rollback, "
            "/packages/junos.old is not valid</output></rpc-reply>"
        )
        mock_execute.side_effect = etree.XML(rsp)
        self.assertRaises(SwRollbackError, self.sw.rollback)

    def test_sw_inventory(self):
        self.sw.dev.rpc.file_list = MagicMock(side_effect=self._mock_manager)
        self.assertEqual(self.sw.inventory, {"current": None, "rollback": None})

    @patch("jnpr.junos.Device.execute")
    def test_sw_reboot(self, mock_execute):
        mock_execute.side_effect = self._mock_manager
        self.sw._multi_MX = True
        self.assertTrue("Shutdown NOW" in self.sw.reboot())

    @patch("jnpr.junos.Device.execute")
    def test_sw_reboot_output_in_reply(self, mock_execute):
        mock_execute.side_effect = self._mock_manager
        self.sw._multi_MX = True
        self.assertTrue("shutdown: [pid 13192]" in self.sw.reboot())

    @patch("jnpr.junos.Device.execute")
    def test_sw_reboot_at(self, mock_execute):
        mock_execute.side_effect = self._mock_manager
        self.assertTrue("Shutdown at" in self.sw.reboot(at="201407091815"))

    @patch("jnpr.junos.Device.execute")
    def test_sw_reboot_multi_re_vc(self, mock_execute):
        mock_execute.side_effect = self._mock_manager
        self.sw._multi_RE = True
        self.sw._multi_VC = False
        self.assertTrue("Shutdown NOW" in self.sw.reboot())

    @patch("jnpr.junos.Device.execute")
    def test_sw_reboot_mixed_vc(self, mock_execute):
        mock_execute.side_effect = self._mock_manager
        self.sw._mixed_VC = True
        self.sw._multi_VC = True
        self.sw.reboot()
        self.assertTrue(
            "all-members"
            in (etree.tostring(mock_execute.call_args[0][0]).decode("utf-8"))
        )

    @patch("jnpr.junos.Device.execute")
    def test_sw_reboot_mixed_vc_all_re_false(self, mock_execute):
        mock_execute.side_effect = self._mock_manager
        self.sw._mixed_VC = True
        self.sw._multi_VC = True
        self.sw.reboot(all_re=False)
        self.assertTrue(
            "all-members"
            not in (etree.tostring(mock_execute.call_args[0][0]).decode("utf-8"))
        )

    @patch("jnpr.junos.Device.execute")
    def test_sw_reboot_exception(self, mock_execute):
        rsp = etree.XML("<rpc-reply><a>test</a></rpc-reply>")
        mock_execute.side_effect = RpcError(rsp=rsp)
        self.assertRaises(Exception, self.sw.reboot)

    @patch("jnpr.junos.Device.execute")
    def test_sw_reboot_exception_RpcTimeoutError(self, mock_execute):
        rsp = (self.dev, "request-reboot", 60)
        mock_execute.side_effect = RpcTimeoutError(*rsp)
        self.assertRaises(Exception, self.sw.reboot)

    @patch("jnpr.junos.Device.execute")
    def test_sw_poweroff(self, mock_execute):
        mock_execute.side_effect = self._mock_manager
        self.sw._multi_MX = True
        self.assertTrue("Shutdown NOW" in self.sw.poweroff())

    @patch("jnpr.junos.Device.execute")
    def test_sw_poweroff_exception(self, mock_execute):
        rsp = etree.XML("<rpc-reply><a>test</a></rpc-reply>")
        mock_execute.side_effect = RpcError(rsp=rsp)
        self.assertRaises(Exception, self.sw.poweroff)

    @patch("jnpr.junos.Device.execute")
    def test_sw_poweroff_multi_re_vc(self, mock_execute):
        mock_execute.side_effect = self._mock_manager
        self.sw._multi_RE = True
        self.sw._multi_VC = False
        self.assertTrue("Shutdown NOW" in self.sw.poweroff())

    @patch("jnpr.junos.Device.execute")
    def test_sw_halt(self, mock_execute):
        mock_execute.side_effect = self._mock_manager
        self.sw._multi_MX = True
        self.assertTrue("Shutdown NOW" in self.sw.halt())

    @patch("jnpr.junos.Device.execute")
    def test_sw_halt_exception(self, mock_execute):
        rsp = etree.XML("<rpc-reply><a>test</a></rpc-reply>")
        mock_execute.side_effect = RpcError(rsp=rsp)
        self.assertRaises(Exception, self.sw.halt)

    @patch("jnpr.junos.Device.execute")
    def test_sw_halt_multi_re_vc(self, mock_execute):
        mock_execute.side_effect = self._mock_manager
        self.sw._multi_RE = True
        self.sw._multi_VC = False
        self.assertTrue("Shutdown NOW" in self.sw.halt())

    @patch("jnpr.junos.Device.execute")
    def test_sw_zeroize(self, mock_execute):
        mock_execute.side_effect = self._mock_manager
        self.sw._multi_MX = True
        self.assertTrue("zeroizing" in self.sw.zeroize())

    @patch("jnpr.junos.Device.execute")
    def test_sw_zeroize_exception(self, mock_execute):
        rsp = etree.XML("<rpc-reply><a>test</a></rpc-reply>")
        mock_execute.side_effect = RpcError(rsp=rsp)
        self.assertRaises(Exception, self.sw.zeroize)

    @patch("jnpr.junos.Device.execute")
    def test_sw_zeroize_vmhost(self, mock_execute):
        mock_execute.side_effect = self._mock_manager
        self.assertTrue("zeroizing vmhost" in self.sw.zeroize(vmhost=True))

    @patch("jnpr.junos.Device.execute")
    def test_sw_zeroize_vmhost_uses_vmhost_rpc(self, mock_execute):
        # Verify that the request-vmhost-zeroize RPC tag is used, not
        # request-system-zeroize, for VMHost-based SRX platforms.
        mock_execute.side_effect = self._mock_manager
        self.sw.zeroize(vmhost=True)
        rpc_call = mock_execute.call_args[0][0]
        self.assertEqual(rpc_call.tag, "request-vmhost-zeroize")

    @patch("jnpr.junos.Device.execute")
    def test_sw_zeroize_non_vmhost_uses_system_rpc(self, mock_execute):
        # Verify that non-vmhost path still uses request-system-zeroize (or
        # its sub-element, e.g. 'local' when 2RE is True and all_re=False).
        mock_execute.side_effect = self._mock_manager
        self.sw.zeroize()
        rpc_call = mock_execute.call_args[0][0]
        self.assertIn(rpc_call.tag, ("request-system-zeroize", "local", "media"))

    @patch("jnpr.junos.Device.execute")
    def test_sw_zeroize_vmhost_exception(self, mock_execute):
        # Exception path: non-warning RpcError on vmhost zeroize must propagate.
        rsp = etree.XML("<rpc-reply><a>test</a></rpc-reply>")
        mock_execute.side_effect = RpcError(rsp=rsp)
        self.assertRaises(Exception, self.sw.zeroize, vmhost=True)

    @patch("jnpr.junos.Device.execute")
    def test_sw_check_pending_install(self, mock_execute):
        mock_execute.side_effect = self._mock_manager
        package = "test.tgz"
        output = self.sw.install(package)
        self.assertFalse(output[0])

    @patch("jnpr.junos.utils.sw.SW.pkgadd")
    def test_sw_check_pending_install_RpcError_continue(self, mock_pkgadd):
        mock_pkgadd.return_value = True, "msg"
        self.assertTrue(self.sw.install("test.tgz", no_copy=True, validate=False)[0])

    def _myprogress(self, dev, report):
        pass

    def _my_scp_progress(self, _path, _total, _xfrd):
        print(_path, _total, _xfrd)

    @contextmanager
    def capture(self, command, *args, **kwargs):
        out, sys.stdout = sys.stdout, StringIO()
        command(*args, **kwargs)
        sys.stdout.seek(0)
        yield sys.stdout.read()
        sys.stdout = out

    def _read_file(self, fname):
        from ncclient.xml_ import NCElement

        fpath = os.path.join(os.path.dirname(__file__), "rpc-reply", fname)
        foo = open(fpath).read()
        rpc_reply = NCElement(
            foo, self.dev._conn._device_handler.transform_reply()
        )._NCElement__doc[0]
        return rpc_reply

    def _mock_manager(self, *args, **kwargs):
        if kwargs and "ignore_warning" not in kwargs:
            # Little hack for mocked execute
            if "dev_timeout" in kwargs:
                if (
                    args
                    and args[0].findtext("package-name")
                    == "/var/tmp/test_no_result.tgz"
                ):
                    return self._read_file(args[0].tag + ".no_result.xml")
                elif (
                    args
                    and args[0].findtext("package-name")
                    == "/var/tmp/test_no_mx80_packages.tgz"
                ):
                    return self._read_file(args[0].tag + ".no_mx80_packages.xml")
                else:
                    return self._read_file(args[0].tag + ".xml")
            if "path" in kwargs:
                if kwargs["path"] == "/packages":
                    return self._read_file("file-list_dir.xml")
            if "normalize" in kwargs and args:
                if args[0].tag == "get-jnu-satellites-information":
                    return self._read_file("get-jnu-satellites-information.xml")
            if args and self._testMethodName == "test_sw_zeroize":
                return self._read_file("request-zeroize.xml")
            if args and self._testMethodName in (
                "test_sw_zeroize_vmhost",
                "test_sw_zeroize_vmhost_uses_vmhost_rpc",
            ):
                return self._read_file("request-vmhost-zeroize.xml")
            if (
                args
                and self._testMethodName == "test_sw_zeroize_non_vmhost_uses_system_rpc"
            ):
                return self._read_file("request-zeroize.xml")
            device_params = kwargs["device_params"]
            device_handler = make_device_handler(device_params)
            session = SSHSession(device_handler)
            return Manager(session, device_handler)
        elif args:
            if self._testMethodName == "test_sw_reboot_output_in_reply":
                return self._read_file("request-reboot-output.xml")
            elif args[0].find("at") is not None:
                return self._read_file("request-reboot-at.xml")
            elif self._testMethodName == "test_sw_check_pending_install":
                if args[0].text == "request-package-check-pending-install":
                    return self._read_file(
                        "request-package-check-pending-install-error.xml"
                    )
            elif (
                self._testMethodName
                == "test_sw_check_pending_install_RpcError_continue"
            ):
                if args[0].text == "request-package-check-pending-install":
                    xml = """<rpc-error>
                        <error-type>protocol</error-type>
                        <error-tag>operation-failed</error-tag>
                        <error-severity>error</error-severity>
                        <error-message>syntax error</error-message>
                        <error-info>
                        <bad-element>request-package-check-pendings-install</bad-element>
                        </error-info>
                        </rpc-error>"""
                    return RpcError(rsp=etree.fromstring(xml))
            else:
                return self._read_file(args[0].tag + ".xml")

    # -------------------------------------------------------------------------
    # _check_satellite_alive tests
    # -------------------------------------------------------------------------

    @patch("jnpr.junos.Device.execute")
    def test_check_satellite_alive_single_up(self, mock_execute):
        mock_execute.side_effect = self._mock_manager
        result = self.sw._check_satellite_alive("sat1")
        self.assertEqual(result, ["sat1"])

    @patch("jnpr.junos.Device.execute")
    def test_check_satellite_alive_multiple_up(self, mock_execute):
        mock_execute.side_effect = self._mock_manager
        result = self.sw._check_satellite_alive(["sat1", "sat2"])
        self.assertEqual(result, ["sat1", "sat2"])

    @patch("jnpr.junos.Device.execute")
    def test_check_satellite_alive_one_down(self, mock_execute):
        mock_execute.side_effect = self._mock_manager
        result = self.sw._check_satellite_alive(["sat1", "sat_down"])
        self.assertEqual(result, ["sat1"])

    @patch("jnpr.junos.Device.execute")
    def test_check_satellite_alive_not_found(self, mock_execute):
        mock_execute.side_effect = self._mock_manager
        result = self.sw._check_satellite_alive("nonexistent")
        self.assertEqual(result, [])

    @patch("jnpr.junos.Device.execute")
    def test_check_satellite_alive_all_down(self, mock_execute):
        mock_execute.side_effect = self._mock_manager
        result = self.sw._check_satellite_alive("sat_down")
        self.assertEqual(result, [])

    @patch("jnpr.junos.Device.execute")
    def test_check_satellite_alive_rpc_error(self, mock_execute):
        mock_execute.side_effect = RpcError(rsp=etree.XML("<rpc-error/>"))
        self.assertRaises(RpcError, self.sw._check_satellite_alive, "sat1")

    # -------------------------------------------------------------------------
    # install with satellite alive check tests
    # -------------------------------------------------------------------------

    @patch("jnpr.junos.utils.sw.SW._check_satellite_alive")
    @patch("jnpr.junos.Device.execute")
    def test_sw_install_satellite_none_alive(self, mock_execute, mock_sat_check):
        mock_execute.side_effect = self._mock_manager
        mock_sat_check.return_value = []
        result = self.sw.install("file", no_copy=True, satellite_name="sat_down")
        self.assertFalse(result[0])
        self.assertIn("No alive satellites", result[1])

    @patch("jnpr.junos.utils.sw.SW._check_satellite_alive")
    @patch("jnpr.junos.Device.execute")
    def test_sw_install_satellite_rpc_error(self, mock_execute, mock_sat_check):
        mock_execute.side_effect = self._mock_manager
        mock_sat_check.side_effect = RpcError(rsp=etree.XML("<rpc-error/>"))
        result = self.sw.install("file", no_copy=True, satellite_name="sat1")
        self.assertFalse(result[0])
        self.assertIn("Problem checking satellite", result[1])

    # -------------------------------------------------------------------------
    # reboot with satellite tests
    # -------------------------------------------------------------------------

    @patch("jnpr.junos.utils.sw.SW._check_satellite_alive")
    @patch("jnpr.junos.Device.execute")
    def test_sw_reboot_with_satellite_name(self, mock_execute, mock_sat_check):
        mock_execute.side_effect = self._mock_manager
        mock_sat_check.return_value = ["sat1"]
        self.sw.reboot(satellite_name="sat1")
        rpc = etree.tostring(mock_execute.call_args[0][0]).decode("utf-8")
        self.assertIn("<device-list>sat1</device-list>", rpc)

    @patch("jnpr.junos.utils.sw.SW._check_satellite_alive")
    @patch("jnpr.junos.Device.execute")
    def test_sw_reboot_with_satellite_name_list(self, mock_execute, mock_sat_check):
        mock_execute.side_effect = self._mock_manager
        mock_sat_check.return_value = ["sat1", "sat2"]
        self.sw.reboot(satellite_name=["sat1", "sat2"])
        rpc = etree.tostring(mock_execute.call_args[0][0]).decode("utf-8")
        self.assertIn("<device-list>sat1</device-list>", rpc)
        self.assertIn("<device-list>sat2</device-list>", rpc)

    @patch("jnpr.junos.utils.sw.SW._check_satellite_alive")
    def test_sw_reboot_satellite_none_alive(self, mock_sat_check):
        mock_sat_check.return_value = []
        self.assertRaises(RpcError, self.sw.reboot, satellite_name="sat_down")

    # -------------------------------------------------------------------------
    # rollback with satellite tests
    # -------------------------------------------------------------------------

    @patch("jnpr.junos.utils.sw.SW._check_satellite_alive")
    @patch("jnpr.junos.Device.execute")
    def test_sw_rollback_with_satellite_name(self, mock_execute, mock_sat_check):
        mock_sat_check.return_value = ["sat1"]
        mock_execute.side_effect = self._mock_manager
        rsp = (
            "<rpc-reply><output>junos-vsrx-12.1X46-D30.2-domestic will "
            "become active at next reboot</output></rpc-reply>"
        )
        mock_execute.side_effect = etree.XML(rsp)
        msg = "junos-vsrx-12.1X46-D30.2-domestic will become active at next reboot"
        self.assertEqual(self.sw.rollback(satellite_name="sat1"), msg)

    @patch("jnpr.junos.utils.sw.SW._check_satellite_alive")
    @patch("jnpr.junos.Device.execute")
    def test_sw_rollback_with_satellite_name_list(self, mock_execute, mock_sat_check):
        mock_sat_check.return_value = ["sat1", "sat2"]
        rsp = (
            "<rpc-reply><output>junos-vsrx-12.1X46-D30.2-domestic will "
            "become active at next reboot</output></rpc-reply>"
        )
        mock_execute.side_effect = etree.XML(rsp)
        self.sw.rollback(satellite_name=["sat1", "sat2"])
        rpc = etree.tostring(mock_execute.call_args[0][0]).decode("utf-8")
        self.assertIn("<device-list>sat1</device-list>", rpc)
        self.assertIn("<device-list>sat2</device-list>", rpc)

    @patch("jnpr.junos.utils.sw.SW._check_satellite_alive")
    def test_sw_rollback_satellite_none_alive(self, mock_sat_check):
        mock_sat_check.return_value = []
        self.assertRaises(SwRollbackError, self.sw.rollback, satellite_name="sat_down")

    # -------------------------------------------------------------------------
    # _install_on_satellites tests
    # -------------------------------------------------------------------------

    @patch("jnpr.junos.utils.sw.SW.pkgadd")
    def test_install_on_satellites_single_re(self, mock_pkgadd):
        """Single-RE satellite: one pkgadd call with device_list."""
        mock_pkgadd.return_value = (True, "installed ok")
        self.dev.facts["satellites_info"] = {
            "sat1": {"2RE": False, "vc_capable": False},
        }
        ok, msg = self.sw._install_on_satellites(
            "/var/tmp/pkg.tgz", ["sat1"], vmhost=False, timeout=1800, validate=False
        )
        self.assertTrue(ok)
        self.assertIn("Satellite sat1:", msg)
        mock_pkgadd.assert_called_once()
        call_kwargs = mock_pkgadd.call_args[1]
        self.assertEqual(call_kwargs["device_list"], ["sat1"])

    @patch("jnpr.junos.utils.sw.SW.pkgadd")
    def test_install_on_satellites_dual_re(self, mock_pkgadd):
        """Dual-RE satellite: two pkgadd calls (re0, re1)."""
        mock_pkgadd.side_effect = [
            (True, "re0 installed"),
            (True, "re1 installed"),
        ]
        self.dev.facts["satellites_info"] = {
            "sat1": {"2RE": True, "vc_capable": False},
        }
        ok, msg = self.sw._install_on_satellites(
            "/var/tmp/pkg.tgz", ["sat1"], vmhost=False, timeout=1800, validate=False
        )
        self.assertTrue(ok)
        self.assertIn("Satellite sat1 RE0:", msg)
        self.assertIn("Satellite sat1 RE1:", msg)
        self.assertEqual(mock_pkgadd.call_count, 2)
        # First call has re0=True
        first_kwargs = mock_pkgadd.call_args_list[0][1]
        self.assertTrue(first_kwargs.get("re0"))
        # Second call has re1=True
        second_kwargs = mock_pkgadd.call_args_list[1][1]
        self.assertTrue(second_kwargs.get("re1"))

    @patch("jnpr.junos.utils.sw.SW.pkgadd")
    def test_install_on_satellites_dual_re_failure(self, mock_pkgadd):
        """Dual-RE satellite: re1 install fails, overall_ok is False."""
        mock_pkgadd.side_effect = [
            (True, "re0 ok"),
            (False, "re1 failed"),
        ]
        self.dev.facts["satellites_info"] = {
            "sat1": {"2RE": True, "vc_capable": False},
        }
        ok, msg = self.sw._install_on_satellites(
            "/var/tmp/pkg.tgz", ["sat1"], vmhost=False, timeout=1800, validate=False
        )
        self.assertFalse(ok)
        self.assertIn("re1 failed", msg)

    @patch("jnpr.junos.utils.sw.SW.pkgadd")
    def test_install_on_satellites_vc_mode(self, mock_pkgadd):
        """VC-capable satellite: pkgadd called with member kwarg."""
        mock_pkgadd.return_value = (True, "vc installed")
        self.dev.facts["satellites_info"] = {
            "sat1": {
                "2RE": False,
                "vc_capable": True,
                "vc_mode": "Enabled",
                "vc_master": "0",
            },
        }
        ok, msg = self.sw._install_on_satellites(
            "/var/tmp/pkg.tgz", ["sat1"], vmhost=False, timeout=1800, validate=False
        )
        self.assertTrue(ok)
        self.assertIn("Satellite sat1 (VC):", msg)
        call_kwargs = mock_pkgadd.call_args[1]
        self.assertEqual(call_kwargs["member"], "0")
        self.assertEqual(call_kwargs["device_list"], ["sat1"])

    @patch("jnpr.junos.utils.sw.SW.pkgadd")
    def test_install_on_satellites_vc_disabled_uses_single(self, mock_pkgadd):
        """VC-capable but Disabled mode: falls through to single-RE path."""
        mock_pkgadd.return_value = (True, "ok")
        self.dev.facts["satellites_info"] = {
            "sat1": {
                "2RE": False,
                "vc_capable": True,
                "vc_mode": "Disabled",
            },
        }
        ok, msg = self.sw._install_on_satellites(
            "/var/tmp/pkg.tgz", ["sat1"], vmhost=False, timeout=1800, validate=False
        )
        self.assertTrue(ok)
        self.assertIn("Satellite sat1:", msg)
        self.assertNotIn("(VC)", msg)

    @patch("jnpr.junos.utils.sw.SW.validate")
    @patch("jnpr.junos.utils.sw.SW.pkgadd")
    def test_install_on_satellites_validate_true(self, mock_pkgadd, mock_validate):
        """validate=True: validate() called before pkgadd for each satellite."""
        mock_validate.return_value = True
        mock_pkgadd.return_value = (True, "ok")
        self.dev.facts["satellites_info"] = {
            "sat1": {"2RE": False, "vc_capable": False},
        }
        ok, msg = self.sw._install_on_satellites(
            "/var/tmp/pkg.tgz", ["sat1"], vmhost=False, timeout=1800, validate=True
        )
        self.assertTrue(ok)
        mock_validate.assert_called_once_with(
            "/var/tmp/pkg.tgz", satellite_name="sat1", dev_timeout=1800
        )
        mock_pkgadd.assert_called_once()

    @patch("jnpr.junos.utils.sw.SW.validate")
    @patch("jnpr.junos.utils.sw.SW.pkgadd")
    def test_install_on_satellites_validate_fails(self, mock_pkgadd, mock_validate):
        """validate=True but validation fails: pkgadd not called, result is False."""
        mock_validate.return_value = False
        self.dev.facts["satellites_info"] = {
            "sat1": {"2RE": False, "vc_capable": False},
        }
        ok, msg = self.sw._install_on_satellites(
            "/var/tmp/pkg.tgz", ["sat1"], vmhost=False, timeout=1800, validate=True
        )
        self.assertFalse(ok)
        self.assertIn("validation failed", msg)
        mock_pkgadd.assert_not_called()

    @patch("jnpr.junos.utils.sw.SW.validate")
    @patch("jnpr.junos.utils.sw.SW.pkgadd")
    def test_install_on_satellites_validate_rpc_error(self, mock_pkgadd, mock_validate):
        """validate raises RpcError (not syntax error): skip satellite."""
        mock_validate.side_effect = RpcError(rsp=etree.XML("<rpc-error/>"))
        self.dev.facts["satellites_info"] = {
            "sat1": {"2RE": False, "vc_capable": False},
        }
        ok, msg = self.sw._install_on_satellites(
            "/var/tmp/pkg.tgz", ["sat1"], vmhost=False, timeout=1800, validate=True
        )
        self.assertFalse(ok)
        self.assertIn("validation raised error", msg)
        mock_pkgadd.assert_not_called()

    @patch("jnpr.junos.utils.sw.SW.validate")
    @patch("jnpr.junos.utils.sw.SW.pkgadd")
    def test_install_on_satellites_validate_syntax_error_continues(
        self, mock_pkgadd, mock_validate
    ):
        """validate raises RpcError with 'syntax error': treat as ok, proceed."""
        err = RpcError(rsp=etree.XML("<rpc-error/>"))
        err.message = "syntax error"
        mock_validate.side_effect = err
        mock_pkgadd.return_value = (True, "ok")
        self.dev.facts["satellites_info"] = {
            "sat1": {"2RE": False, "vc_capable": False},
        }
        ok, msg = self.sw._install_on_satellites(
            "/var/tmp/pkg.tgz", ["sat1"], vmhost=False, timeout=1800, validate=True
        )
        self.assertTrue(ok)
        mock_pkgadd.assert_called_once()

    @patch("jnpr.junos.utils.sw.SW.pkgadd")
    def test_install_on_satellites_multiple_satellites(self, mock_pkgadd):
        """Multiple satellites: each gets its own pkgadd call."""
        mock_pkgadd.side_effect = [
            (True, "sat1 ok"),
            (True, "sat2 ok"),
        ]
        self.dev.facts["satellites_info"] = {
            "sat1": {"2RE": False, "vc_capable": False},
            "sat2": {"2RE": False, "vc_capable": False},
        }
        ok, msg = self.sw._install_on_satellites(
            "/var/tmp/pkg.tgz",
            ["sat1", "sat2"],
            vmhost=False,
            timeout=1800,
            validate=False,
        )
        self.assertTrue(ok)
        self.assertEqual(mock_pkgadd.call_count, 2)
        # Verify each call used different device_list
        self.assertEqual(mock_pkgadd.call_args_list[0][1]["device_list"], ["sat1"])
        self.assertEqual(mock_pkgadd.call_args_list[1][1]["device_list"], ["sat2"])

    @patch("jnpr.junos.utils.sw.SW.pkgadd")
    def test_install_on_satellites_no_facts_uses_single_path(self, mock_pkgadd):
        """Satellite not in satellites_info: defaults to single-RE path."""
        mock_pkgadd.return_value = (True, "ok")
        self.dev.facts["satellites_info"] = {}
        ok, msg = self.sw._install_on_satellites(
            "/var/tmp/pkg.tgz",
            ["unknown_sat"],
            vmhost=False,
            timeout=1800,
            validate=False,
        )
        self.assertTrue(ok)
        self.assertIn("Satellite unknown_sat:", msg)

    @patch("jnpr.junos.utils.sw.SW.pkgadd")
    def test_install_on_satellites_vmhost_passed(self, mock_pkgadd):
        """vmhost=True is passed through to pkgadd."""
        mock_pkgadd.return_value = (True, "ok")
        self.dev.facts["satellites_info"] = {
            "sat1": {"2RE": False, "vc_capable": False},
        }
        ok, msg = self.sw._install_on_satellites(
            "/var/tmp/pkg.tgz", ["sat1"], vmhost=True, timeout=1800, validate=False
        )
        self.assertTrue(ok)
        call_kwargs = mock_pkgadd.call_args[1]
        self.assertTrue(call_kwargs["vmhost"])

    # -------------------------------------------------------------------------
    # install() with satellite_name end-to-end tests
    # -------------------------------------------------------------------------

    @patch("jnpr.junos.utils.sw.SW._install_on_satellites")
    @patch("jnpr.junos.utils.sw.SW._check_satellite_alive")
    @patch("jnpr.junos.Device.execute")
    def test_sw_install_satellite_calls_install_on_satellites(
        self, mock_execute, mock_sat_check, mock_install_sat
    ):
        """install(satellite_name=...) delegates to _install_on_satellites."""
        mock_execute.side_effect = self._mock_manager
        mock_sat_check.return_value = ["sat1"]
        mock_install_sat.return_value = (True, "done")
        ok, msg = self.sw.install("test.tgz", no_copy=True, satellite_name="sat1")
        self.assertTrue(ok)
        mock_install_sat.assert_called_once()
        call_args = mock_install_sat.call_args
        self.assertEqual(call_args[0][1], ["sat1"])  # alive_satellites

    @patch("jnpr.junos.utils.sw.SW._install_on_satellites")
    @patch("jnpr.junos.utils.sw.SW._check_satellite_alive")
    @patch("jnpr.junos.Device.execute")
    def test_sw_install_satellite_multiple_alive(
        self, mock_execute, mock_sat_check, mock_install_sat
    ):
        """install(satellite_name=[...]) passes all alive satellites."""
        mock_execute.side_effect = self._mock_manager
        mock_sat_check.return_value = ["sat1", "sat2"]
        mock_install_sat.return_value = (True, "all ok")
        ok, msg = self.sw.install(
            "test.tgz", no_copy=True, satellite_name=["sat1", "sat2"]
        )
        self.assertTrue(ok)
        call_args = mock_install_sat.call_args
        self.assertEqual(call_args[0][1], ["sat1", "sat2"])


if __name__ == "__main__":
    suite = unittest.TestLoader().loadTestsFromTestCase(TestSW)
    unittest.TextTestRunner(verbosity=2).run(suite)
