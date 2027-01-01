# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""``load_and_validate_cert`` and ``get_cert_fingerprint`` of ``shared/cert_utils.py``.

The tests share one key and one good certificate; each writes its own files.
"""
import hashlib

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import serialization

from shared.cert_utils import CertificateError, get_cert_fingerprint, load_and_validate_cert

from ._cert_utils_helpers import _quick_cert, _quick_key, _write_pem


@pytest.fixture(scope='module')
def good_cert(small_key):
    return _quick_cert(small_key)


@pytest.fixture
def files(tmp_path, good_cert, small_key):
    """Paths of a good certificate and its key."""
    paths = tmp_path / 'c.pem', tmp_path / 'k.pem'
    _write_pem(good_cert, small_key, *paths)
    return paths


class TestLoadAndValidateCert:

    def test_valid_cert_loads(self, files, good_cert):
        assert load_and_validate_cert(*files) == good_cert

    def test_accepts_strings(self, files):
        assert isinstance(load_and_validate_cert(*map(str, files)), x509.Certificate)

    def test_expired_cert_raises(self, files, small_key):
        _write_pem(_quick_cert(small_key, days_valid=-1, backdate_hours=48), small_key, *files)
        with pytest.raises(CertificateError, match='expired'):
            load_and_validate_cert(*files)

    def test_mismatched_key_raises(self, files, good_cert):
        _write_pem(good_cert, _quick_key(), *files)
        with pytest.raises(CertificateError, match='(?i)key.*match'):
            load_and_validate_cert(*files)

    @pytest.mark.parametrize('position, message', [(0, 'parse certificate'), (1, 'parse private key')],
                             ids=['cert', 'key'])
    def test_a_file_that_is_no_pem_raises(self, files, position, message):
        files[position].write_text('not a PEM file')
        with pytest.raises(CertificateError, match=message):
            load_and_validate_cert(*files)

    @pytest.mark.parametrize('position, message', [(0, 'parse certificate'), (1, 'parse private key')],
                             ids=['cert', 'key'])
    def test_a_missing_file_raises(self, files, position, message):
        files[position].unlink()
        with pytest.raises(CertificateError, match=message):
            load_and_validate_cert(*files)


class TestGetCertFingerprint:

    def test_is_the_lowercase_sha256_of_the_der_form(self, good_cert):
        fingerprint = get_cert_fingerprint(good_cert)
        der = good_cert.public_bytes(serialization.Encoding.DER)
        assert fingerprint == hashlib.sha256(der).hexdigest()
        assert len(fingerprint) == 64 and set(fingerprint) <= set('0123456789abcdef')
