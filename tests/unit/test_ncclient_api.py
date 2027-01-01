import unittest
from unittest.mock import MagicMock, patch

from jnpr.junos import Console, Device
from jnpr.junos import jxml as JXML
from jnpr.junos.decorators import ignoreWarnDecorator
from jnpr.junos.device import NCCLIENT_FILTER_XML, _has_filter_xml
from lxml import etree
from ncclient.operations import RPCError


class _PublicRootElement:
    """Stub NCElement exposing only the ncclient >= 0.9.0 public `.root` attribute."""

    def __init__(self, doc):
        self._doc = doc

    @property
    def root(self):
        return self._doc

    @property
    def _NCElement__doc(self):
        raise AssertionError(
            "Private _NCElement__doc must not be accessed when .root exists"
        )


class _LegacyDocElement:
    """Stub NCElement exposing only the ncclient < 0.9.0 `._NCElement__doc` attribute."""

    def __init__(self, doc):
        self._NCElement__doc = doc


class _PublicHandlerConn:
    """Stub Manager defining `device_handler` and `session()` on the class."""

    def __init__(self, handler, session):
        self._handler = handler
        self._sess = session

    @property
    def device_handler(self):
        return self._handler

    @property
    def _device_handler(self):
        raise AssertionError(
            "Private _device_handler must not be accessed on ncclient >= 0.9.0"
        )

    def session(self):
        return self._sess

    @property
    def _session(self):
        raise AssertionError(
            "Private _session must not be accessed when session() works"
        )


class _NotImplementedSessionConn:
    """Stub Manager whose `session()` method raises NotImplementedError."""

    def __init__(self, handler, session):
        self._device_handler = handler
        self._session = session

    def session(self):
        raise NotImplementedError("session() not implemented")


class _LegacyRpcGetattrConn:
    """Stub Manager mimicking ncclient < 0.8.0 where unknown attrs become RPC callables."""

    def __init__(self, handler, session):
        self._device_handler = handler
        self._session = session

    def __getattr__(self, name):
        def _rpc(*args, **kwargs):
            raise AssertionError(
                "Unexpected RPC fallback via __getattr__ for attribute: %s" % name
            )

        return _rpc


class TestNcclientPublicApi(unittest.TestCase):
    def test_rpc_reply_uses_public_root_on_ncclient_09(self):
        dev = Device(host="192.0.2.1", user="test", gather_facts=False)
        expected = etree.Element("rpc-reply")
        dev._conn = MagicMock()
        dev._conn.rpc.return_value = _PublicRootElement(expected)

        result = dev._rpc_reply(etree.Element("get-software-information"))
        self.assertIs(result, expected)

    def test_rpc_reply_falls_back_to_private_doc_on_legacy_ncclient(self):
        dev = Device(host="192.0.2.1", user="test", gather_facts=False)
        expected = etree.Element("rpc-reply")
        dev._conn = MagicMock()
        dev._conn.rpc.return_value = _LegacyDocElement(expected)

        result = dev._rpc_reply(etree.Element("get-software-information"))
        self.assertIs(result, expected)

    def test_cscript_conf_uses_public_root_when_available(self):
        expected = etree.Element("configuration")
        with (
            patch("jnpr.junos.jxml.manager.make_device_handler") as mock_handler,
            patch(
                "jnpr.junos.jxml.NCElement",
                return_value=_PublicRootElement(expected),
            ),
        ):
            mock_handler.return_value.transform_reply.return_value = lambda: b""
            result = JXML.cscript_conf("<rpc-reply/>")
        self.assertIs(result, expected)

    def test_console_rpc_reply_uses_public_root_when_available(self):
        console = Console.__new__(Console)
        console._huge_tree = False
        console._tty = MagicMock()
        console._tty.nc.rpc.return_value = "<rpc-reply/>"
        console.junos_dev_handler = MagicMock()
        console.junos_dev_handler.transform_reply.return_value = b""
        expected = etree.Element("rpc-reply")

        with patch(
            "jnpr.junos.console.NCElement",
            return_value=_PublicRootElement(expected),
        ):
            result = console._rpc_reply(etree.Element("get-software-information"))
        self.assertIs(result, expected)

    def test_ignore_warn_decorator_uses_public_root_when_available(self):
        ns = "urn:ietf:params:xml:ns:netconf:base:1.0"
        warning_xml = etree.fromstring(
            f'<rpc-reply xmlns="{ns}">'
            "<rpc-error>"
            "<error-severity>warning</error-severity>"
            "<error-message>benign warning</error-message>"
            "</rpc-error>"
            "<ok/>"
            "</rpc-reply>"
        )
        rpc_err = RPCError(warning_xml.find(f"{{{ns}}}rpc-error"))
        stripped_xml = etree.fromstring("<rpc-reply><ok/></rpc-reply>")

        class _DummyDev:
            def transform(self):
                return lambda: b""

            @ignoreWarnDecorator
            def call_rpc(self, ignore_warning=False):
                raise rpc_err

        with patch(
            "jnpr.junos.decorators.NCElement",
            return_value=_PublicRootElement(stripped_xml),
        ):
            result = _DummyDev().call_rpc(ignore_warning=True)
        self.assertEqual(result.tag, "rpc-reply")
        self.assertIsNotNone(result.find("ok"))

    def test_transform_uses_public_device_handler_on_ncclient_09(self):
        dev = Device(host="192.0.2.1", user="test", gather_facts=False)
        handler = MagicMock()

        def initial_transform():
            return b"initial"

        def updated_transform():
            return b"updated"

        handler.transform_reply = initial_transform
        dev._conn = _PublicHandlerConn(handler, MagicMock())

        self.assertIs(dev.transform, initial_transform)

        dev.transform = updated_transform
        self.assertIs(handler.transform_reply, updated_transform)

    def test_transform_avoids_getattr_trap_on_legacy_ncclient(self):
        dev = Device(host="192.0.2.1", user="test", gather_facts=False)
        handler = MagicMock()

        def legacy_transform():
            return b"legacy"

        def legacy_updated():
            return b"legacy-updated"

        handler.transform_reply = legacy_transform
        dev._conn = _LegacyRpcGetattrConn(handler, MagicMock())

        self.assertIs(dev.transform, legacy_transform)

        dev.transform = legacy_updated
        self.assertIs(handler.transform_reply, legacy_updated)

    @patch("jnpr.junos.device.netconf_ssh.connect")
    def test_open_uses_public_session_add_listener(self, mock_connect):
        handler = MagicMock()
        handler.transform_reply = lambda: b""
        session = MagicMock()
        mock_connect.return_value = _PublicHandlerConn(handler, session)

        dev = Device(host="192.0.2.1", user="test", gather_facts=False)
        dev.open()

        session.add_listener.assert_called_once()

    @patch("jnpr.junos.device.netconf_ssh.connect")
    def test_open_falls_back_to_private_session_on_not_implemented(self, mock_connect):
        handler = MagicMock()
        handler.transform_reply = lambda: b""
        session = MagicMock()
        mock_connect.return_value = _NotImplementedSessionConn(handler, session)

        dev = Device(host="192.0.2.1", user="test", gather_facts=False)
        dev.open()

        session.add_listener.assert_called_once()

    @patch("jnpr.junos.device.netconf_ssh.connect")
    def test_open_avoids_getattr_trap_for_session_on_legacy_ncclient(
        self, mock_connect
    ):
        handler = MagicMock()
        handler.transform_reply = lambda: b""
        session = MagicMock()
        mock_connect.return_value = _LegacyRpcGetattrConn(handler, session)

        dev = Device(host="192.0.2.1", user="test", gather_facts=False)
        dev.open()

        session.add_listener.assert_called_once()

    def test_has_filter_xml_checks_parameter_name_not_count(self):
        def two_args(self, rpc):
            return None

        def three_args_with_filter(self, rpc, filter_xml=None):
            return None

        def four_args_with_filter(self, rpc, filter_xml=None, extra=None):
            return None

        def three_args_without_filter(self, rpc, other=None):
            return None

        self.assertFalse(_has_filter_xml(two_args))
        self.assertTrue(_has_filter_xml(three_args_with_filter))
        self.assertTrue(_has_filter_xml(four_args_with_filter))
        self.assertFalse(_has_filter_xml(three_args_without_filter))
        self.assertTrue(NCCLIENT_FILTER_XML)
