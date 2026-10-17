"""
@module: test_addresses_service
"""

from unittest import TestCase
from unittest.mock import MagicMock

import requests

from application.services.addresses_service import AddressesService
from utils.exceptions.common_exceptions import (
    ExternalServiceException,
    NotFoundException,
)

VIA_CEP_PAYLOAD = {
    "cep": "90160-091",
    "logradouro": "Avenida Ipiranga",
    "bairro": "Praia de Belas",
    "localidade": "Porto Alegre",
    "uf": "rs",
}


class TestAddressesService(TestCase):
    """Test AddressesService class"""

    def setUp(self):
        self.client = MagicMock()
        self.sut = AddressesService(via_cep_client=self.client)

    def test_find_by_zip_code_success(self):
        """A known zip code answers with street, city and uppercase state"""
        self.client.get_address.return_value = VIA_CEP_PAYLOAD

        address = self.sut.find_by_zip_code(zip_code="90160-091")

        self.assertEqual(address.street, "Avenida Ipiranga")
        self.assertEqual(address.city, "Porto Alegre")
        self.assertEqual(address.state, "RS")
        self.assertEqual(address.zip_code, "90160091")

    def test_find_by_zip_code_strips_formatting(self):
        """The directory is always called with digits only"""
        self.client.get_address.return_value = VIA_CEP_PAYLOAD

        self.sut.find_by_zip_code(zip_code="90160-091")

        self.client.get_address.assert_called_once_with(zip_code="90160091")

    def test_find_by_zip_code_accepts_an_empty_street(self):
        """Zip codes covering a whole city answer without a street"""
        self.client.get_address.return_value = {**VIA_CEP_PAYLOAD, "logradouro": ""}

        address = self.sut.find_by_zip_code(zip_code="90160091")

        self.assertEqual(address.street, "")
        self.assertEqual(address.city, "Porto Alegre")

    def test_find_by_zip_code_unknown(self):
        """A zip code the directory does not know answers 404"""
        self.client.get_address.return_value = None

        with self.assertRaises(NotFoundException):
            self.sut.find_by_zip_code(zip_code="99999999")

    def test_find_by_zip_code_with_wrong_length(self):
        """A malformed zip code never reaches the directory"""
        with self.assertRaises(NotFoundException):
            self.sut.find_by_zip_code(zip_code="123")

        self.client.get_address.assert_not_called()

    def test_find_by_zip_code_directory_down(self):
        """A directory outage answers 503, not 500"""
        self.client.get_address.side_effect = requests.RequestException("timeout")

        with self.assertRaises(ExternalServiceException) as ctx:
            self.sut.find_by_zip_code(zip_code="90160091")

        self.assertEqual(ctx.exception.status_code, 503)
