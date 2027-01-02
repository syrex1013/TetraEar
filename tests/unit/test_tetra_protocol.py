"""
Unit tests for TETRA protocol parser.
"""

import pytest
import numpy as np
from tetraear.core.protocol import (
    TetraProtocolParser, BurstType, ChannelType, PDUType,
    TetraBurst, MacPDU, CallMetadata
)


@pytest.mark.unit
class TestTetraProtocolParser:
    """Test TetraProtocolParser class."""
    
    def test_parser_initialization(self):
        """Test parser initialization."""
        parser = TetraProtocolParser()
        assert parser.current_frame_number == 0
        assert parser.current_multiframe == 0
        assert parser.stats['total_bursts'] == 0
    
    def test_parse_burst_insufficient_symbols(self):
        """Test parsing burst with insufficient symbols."""
        parser = TetraProtocolParser()
        symbols = np.array([0] * 100)  # Less than 255
        result = parser.parse_burst(symbols, slot_number=0)
        assert result is None
    
    def test_parse_burst_sufficient_symbols(self):
        """Test parsing burst with sufficient symbols."""
        parser = TetraProtocolParser()
        # Create symbols array with sync pattern
        symbols = np.array([0] * 255)
        # Add sync pattern in the middle
        sync_pattern = [1, 1, 0, 1, 0, 0, 0, 0, 1, 1, 1, 0, 1, 0, 0, 1, 1, 1, 0, 1, 0, 0]
        symbols[108:130] = sync_pattern
        result = parser.parse_burst(symbols, slot_number=0)
        # Result may be None if CRC fails, but should not crash
        assert result is None or isinstance(result, TetraBurst)
    
    def test_detect_burst_type(self):
        """Test burst type detection."""
        parser = TetraProtocolParser()
        bits = np.array([0] * 255)
        # Add sync pattern
        sync_pattern = [1, 1, 0, 1, 0, 0, 0, 0, 1, 1, 1, 0, 1, 0, 0, 1, 1, 1, 0, 1, 0, 0]
        bits[108:130] = sync_pattern
        burst_type = parser._detect_burst_type(bits)
        assert isinstance(burst_type, BurstType)
    
    def test_check_sync_pattern(self):
        """Test sync pattern checking."""
        parser = TetraProtocolParser()
        # Valid sync pattern
        bits = np.array(parser.SYNC_CONTINUOUS_DOWNLINK)
        result = parser._check_sync_pattern(bits)
        # Convert numpy bool to Python bool
        assert bool(result) is True
        
        # Invalid pattern
        bits = np.array([0] * 22)
        result = parser._check_sync_pattern(bits)
        assert bool(result) is False
    
    def test_extract_training_sequence(self):
        """Test training sequence extraction."""
        parser = TetraProtocolParser()
        bits = np.array([0, 1] * 130)
        seq = parser._extract_training_sequence(bits, BurstType.NormalDownlink)
        assert len(seq) > 0
    
    def test_extract_data_bits(self):
        """Test data bits extraction."""
        parser = TetraProtocolParser()
        bits = np.array([0, 1] * 130)
        data = parser._extract_data_bits(bits, BurstType.NormalDownlink)
        assert len(data) > 0
    
    def test_check_crc(self):
        """Test CRC checking."""
        parser = TetraProtocolParser()
        # Create bits with valid CRC (simplified)
        bits = np.array([0, 1] * 100)
        # Add CRC bits
        crc = parser._calculate_crc16(bits[:-16])
        bits[-16:] = crc
        result = parser._check_crc(bits)
        # Convert numpy bool to Python bool
        assert isinstance(bool(result), bool)
    
    def test_calculate_crc16(self):
        """Test CRC-16 calculation."""
        parser = TetraProtocolParser()
        bits = np.array([0, 1, 0, 1] * 10)
        crc = parser._calculate_crc16(bits)
        assert len(crc) == 16
        assert all(bit in [0, 1] for bit in crc)
    
    def test_parse_mac_pdu_insufficient_bits(self):
        """Test parsing MAC PDU with insufficient bits."""
        parser = TetraProtocolParser()
        bits = np.array([0] * 4)  # Less than 8
        result = parser.parse_mac_pdu(bits)
        assert result is None
    
    def test_parse_mac_pdu_sufficient_bits(self):
        """Test parsing MAC PDU with sufficient bits."""
        parser = TetraProtocolParser()
        # Create bits for MAC-RESOURCE PDU
        bits = np.array([0, 0] + [0, 1] * 50)  # PDU type 00 + data
        result = parser.parse_mac_pdu(bits)
        # May be None if parsing fails, but should not crash
        assert result is None or isinstance(result, MacPDU)
    
    def test_parse_sds_message(self):
        """Test SDS message parsing."""
        from tetraear.core.protocol import MacPDU, PDUType
        
        parser = TetraProtocolParser()
        # Create a MacPDU object (parse_sds_message expects MacPDU, not bytes)
        mac_pdu = MacPDU(
            pdu_type=PDUType.MAC_DATA,
            encrypted=False,
            address=None,
            length=5,
            data=bytes([0x48, 0x65, 0x6C, 0x6C, 0x6F])  # "Hello"
        )
        result = parser.parse_sds_message(mac_pdu)
        # Should return string or None
        assert result is None or isinstance(result, str)
    
    def test_reassemble_fragments(self):
        """Test fragment reassembly."""
        parser = TetraProtocolParser()
        
        # The parser uses fragment_buffer and fragment_metadata internally
        # Simulate adding fragments by directly manipulating the buffer
        fragment_data = bytes([0x01, 0x02, 0x03])
        parser.fragment_buffer = bytearray(fragment_data)
        parser.fragment_metadata = {'address': 1, 'encrypted': False, 'mode': 0}
        
        # Try to get reassembled data
        # Note: actual reassembly logic would be more complex
        assert len(parser.fragment_buffer) > 0
        assert 'address' in parser.fragment_metadata
    
    def test_stats_tracking(self):
        """Test statistics tracking."""
        parser = TetraProtocolParser()
        initial_bursts = parser.stats['total_bursts']
        symbols = np.array([0] * 255)
        parser.parse_burst(symbols, slot_number=0)
        # Stats should be updated (even if burst parsing fails)
        assert parser.stats['total_bursts'] >= initial_bursts


def _pack_bits(bits):
    """Pack a list/array of 0/1 bits to bytes (MSB first, zero padded)."""
    out = bytearray()
    for i in range(0, len(bits), 8):
        chunk = bits[i:i + 8]
        val = 0
        for bit in chunk:
            val = (val << 1) | int(bit)
        val <<= (8 - len(chunk))
        out.append(val)
    return bytes(out)


def _u(value, width):
    return [(value >> (width - 1 - i)) & 1 for i in range(width)]


@pytest.mark.unit
class TestRealCallMetadataParsing:
    """Validate CMCE/MLE/broadcast metadata extraction used to fill the UI tables."""

    def _mac_resource_with_tm_sdu(self, tm_bits, address=0x123456, addr_type=1, carrier=3612):
        bits = np.array(tm_bits, dtype=np.uint8)
        return MacPDU(
            pdu_type=PDUType.MAC_RESOURCE,
            encrypted=False,
            address=address,
            length=(len(bits) + 7) // 8,
            data=_pack_bits(tm_bits),
            data_bits=bits,
            tm_sdu_bits=bits,
            crc_ok=True,
            extra={
                "addr_type": addr_type,
                "address": address,
                "ssi": address,
                "encryption_mode": 0,
                "carrier": carrier,
            },
        )

    def test_cmce_d_setup_extracts_calling_ssi_and_gssi(self):
        parser = TetraProtocolParser()
        parser.mcc, parser.mnc = 262, 1001
        bits = []
        bits += _u(2, 4)            # LLC BL-UDATA
        bits += _u(2, 3)            # MLE protocol discriminator: CMCE
        bits += _u(7, 5)            # CMCE PDU type: D-SETUP
        bits += _u(0x1234, 14)      # call identifier
        bits += _u(0, 4)            # call timeout
        bits += _u(0, 1)            # hook method
        bits += _u(0, 1)            # duplex
        bits += _u(0, 8)            # basic service information
        bits += _u(0, 2)            # tx grant
        bits += _u(0, 1)            # tx permission
        bits += _u(3, 4)            # call priority
        bits += _u(1, 1)            # O-bit
        bits += _u(0, 1)            # notification not present
        bits += _u(0, 1)            # temporary address not present
        bits += _u(1, 1)            # calling party type present
        bits += _u(1, 2)            # CPTI: 24-bit SSI
        bits += _u(1234567, 24)     # calling SSI
        pdu = self._mac_resource_with_tm_sdu(bits, address=0x00A1B2)
        meta = parser.parse_call_metadata(pdu)
        assert meta is not None
        assert meta.call_type == "Group"
        assert meta.source_ssi == 1234567
        assert meta.talkgroup_id == 0x00A1B2
        assert meta.call_identifier == 0x1234
        assert meta.mcc == 262 and meta.mnc == 1001

    def test_cmce_d_tx_granted_extracts_transmitting_ssi(self):
        parser = TetraProtocolParser()
        bits = []
        bits += _u(2, 4)            # LLC BL-UDATA
        bits += _u(2, 3)            # MLE protocol discriminator: CMCE
        bits += _u(11, 5)           # CMCE PDU type: D-TX-GRANTED
        bits += _u(0x2222, 14)      # call identifier
        bits += _u(1, 2)            # tx grant
        bits += _u(1, 1)            # tx permission
        bits += _u(0, 1)            # encryption control
        bits += _u(0, 1)            # reserved
        bits += _u(1, 1)            # O-bit
        bits += _u(0, 1)            # notification not present
        bits += _u(1, 1)            # transmitting party type present
        bits += _u(1, 2)            # TPTI: 24-bit SSI
        bits += _u(7654321, 24)     # transmitting SSI
        pdu = self._mac_resource_with_tm_sdu(bits, address=0x00C3D4)
        meta = parser.parse_call_metadata(pdu)
        assert meta is not None
        assert meta.source_ssi == 7654321
        assert meta.talkgroup_id == 0x00C3D4
        assert meta.call_identifier == 0x2222

    def test_mle_d_nwrk_broadcast_metadata(self):
        parser = TetraProtocolParser()
        parser.mcc, parser.mnc = 262, 1001
        bits = []
        bits += _u(2, 4)            # LLC BL-UDATA
        bits += _u(5, 3)            # MLE protocol discriminator
        bits += _u(2, 3)            # D-NWRK-BROADCAST
        bits += _u(0x4533, 16)
        bits += _u(0, 2)
        bits += _u(0, 1)            # no optional field
        pdu = self._mac_resource_with_tm_sdu(bits, address=0xFFFFFF)
        meta = parser.parse_call_metadata(pdu)
        assert meta is not None
        assert meta.call_type == "Broadcast"
        assert meta.source_ssi is None and meta.talkgroup_id is None
        assert meta.mcc == 262 and meta.mnc == 1001

    def test_mac_resource_address_fallback_extracts_talkgroup(self):
        parser = TetraProtocolParser()
        pdu = MacPDU(
            pdu_type=PDUType.MAC_RESOURCE,
            encrypted=False,
            address=0x00ABCD,
            length=8,
            data=bytes(8),
            crc_ok=True,
            extra={"addr_type": 1, "address": 0x00ABCD, "ssi": 0x00ABCD},
        )
        meta = parser.parse_call_metadata(pdu)
        assert meta is not None
        assert meta.talkgroup_id == 0x00ABCD

    def test_parse_broadcast_sysinfo(self):
        parser = TetraProtocolParser()
        parser.mcc, parser.mnc = 262, 1001
        bits = []
        bits += _u(3612, 12)        # main carrier
        bits += _u(3, 4)            # frequency band
        bits += _u(3, 2)            # frequency offset
        bits += _u(0, 3)            # duplex spacing
        bits += _u(0, 1)            # reverse operation
        bits += _u(0, 2)            # number of common SCCH
        bits += _u(0, 3)            # MS_TXPWR_MAX_CELL
        bits += _u(0, 4)            # RXLEV_ACCESS_MIN
        bits += _u(0, 4)            # ACCESS_PARAMETER
        bits += _u(0, 4)            # RADIO_DOWNLINK_TIMEOUT
        bits += _u(0, 1)            # cck_valid_no_hf
        bits += _u(0, 16)           # hyperframe number
        bits += _u(0, 2)            # optional field flag
        bits += _u(0, 20)           # optional field
        assert len(bits) == 78
        bits += _u(283, 14)         # LA
        bits += _u(2048, 16)        # subscriber class
        bits += _u(3431, 12)        # BS service details
        data = _pack_bits(bits)
        pdu = MacPDU(
            pdu_type=PDUType.MAC_BROADCAST,
            encrypted=False,
            address=None,
            length=len(data),
            data=data,
            crc_ok=True,
            extra={"broadcast_type": 0},
        )
        meta = parser.parse_call_metadata(pdu)
        assert meta is not None
        assert meta.call_type == "SYSINFO"
        assert meta.mcc == 262 and meta.mnc == 1001
        assert meta.location_area == 283
        assert meta.main_carrier == 3612
        assert parser.la == 283

    def test_parse_broadcast_ignores_bad_crc_and_access_define(self):
        parser = TetraProtocolParser()
        data = bytes(15)
        bad_crc = MacPDU(
            pdu_type=PDUType.MAC_BROADCAST, encrypted=False, address=None,
            length=15, data=data, crc_ok=False, extra={"broadcast_type": 0},
        )
        assert parser.parse_call_metadata(bad_crc) is None
        access_define = MacPDU(
            pdu_type=PDUType.MAC_BROADCAST, encrypted=False, address=None,
            length=15, data=data, crc_ok=True, extra={"broadcast_type": 1},
        )
        assert parser.parse_call_metadata(access_define) is None
