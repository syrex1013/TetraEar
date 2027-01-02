"""
Signal processing module for TETRA demodulation.

Implements π/4-DQPSK demodulation according to TETRA specifications:
- ETSI EN 300 392-2 V3.2.1 (Air Interface)
- Symbol rate: 18 kHz
- Channel bandwidth: 25 kHz
- Modulation: π/4-DQPSK with phase transitions per Table 5.1
"""

import numpy as np
import logging

try:
    from scipy import signal as scipy_signal
except Exception:  # pragma: no cover - optional dependency
    scipy_signal = None

logger = logging.getLogger(__name__)


class SignalProcessor:
    """Processes raw IQ samples for TETRA demodulation."""
    
    def __init__(self, sample_rate=2.4e6):
        """
        Initialize signal processor.
        
        Args:
            sample_rate: Sample rate in Hz (default: 2.4 MHz per TETRA spec)
        """
        self.sample_rate = sample_rate
        # TETRA uses π/4-DQPSK modulation at 18 kHz symbol rate
        self.symbol_rate = 18000  # Hz (TETRA standard symbol rate)
        self.samples_per_symbol = int(sample_rate / self.symbol_rate)
        # Store symbols for voice extraction
        self.symbols = None
        self.symbol_confidence = None
        
    def resample(self, samples, target_rate):
        """
        Resample signal to target rate.
        
        Args:
            samples: Input samples
            target_rate: Target sample rate
            
        Returns:
            Resampled samples
        """
        num_samples = len(samples)
        new_num_samples = int(num_samples * target_rate / self.sample_rate)
        if scipy_signal is not None:
            resampled = scipy_signal.resample(samples, new_num_samples)
        else:
            # Fallback: linear interpolation resample
            x_old = np.linspace(0, 1, num_samples, endpoint=False)
            x_new = np.linspace(0, 1, new_num_samples, endpoint=False)
            resampled = np.interp(x_new, x_old, samples).astype(samples.dtype)
        return resampled
    
    def filter_signal(self, samples, bandwidth=25000, sample_rate=None):
        """
        Apply bandpass filter to isolate TETRA signal channel.
        
        TETRA channels use 25 kHz bandwidth. For baseband IQ signals,
        a lowpass filter is applied to remove out-of-band noise.
        
        Args:
            samples: Input samples
            bandwidth: Filter bandwidth in Hz (default: 25 kHz for TETRA)
            sample_rate: Sample rate in Hz (optional, defaults to self.sample_rate)
            
        Returns:
            Filtered samples
        """
        if len(samples) == 0:
            return samples
        
        fs = sample_rate if sample_rate is not None else self.sample_rate
        nyquist = fs / 2
        
        # Design Butterworth lowpass filter for baseband signal
        # Filter should pass TETRA channel bandwidth (25 kHz)
        cutoff = (bandwidth / 2) / nyquist
        cutoff = min(0.99, max(0.01, cutoff))  # Ensure valid range
        
        try:
            if scipy_signal is None:
                return self._fir_filter(samples, bandwidth / 2, fs)
            b, a = scipy_signal.butter(4, cutoff, btype='low')
            filtered = scipy_signal.filtfilt(b, a, samples)
            return filtered
        except Exception as e:
            logger.warning(f"Filter design failed, using unfiltered samples: {e}")
            return samples
    
    def frequency_shift(self, samples, freq_offset, sample_rate=None):
        """
        Apply frequency correction.
        
        Args:
            samples: Input samples
            freq_offset: Frequency offset in Hz
            sample_rate: Sample rate in Hz (optional, defaults to self.sample_rate)
            
        Returns:
            Frequency-shifted samples
        """
        fs = sample_rate if sample_rate is not None else self.sample_rate
        t = np.arange(len(samples)) / fs
        shift = np.exp(-1j * 2 * np.pi * freq_offset * t)
        return samples * shift
    
    def demodulate_dqpsk(self, samples):
        """
        Demodulate π/4-DQPSK signal according to TETRA specifications.
        
        TETRA uses π/4-DQPSK with phase transitions:
        - Bits (1,1) -> -3π/4
        - Bits (0,1) -> +3π/4  
        - Bits (0,0) -> +π/4
        - Bits (1,0) -> -π/4
        
        Reference: ETSI EN 300 392-2 V3.2.1, Table 5.1
        
        Args:
            samples: Input complex samples
            
        Returns:
            Demodulated symbols (0-3 mapping to bit pairs)
        """
        if len(samples) < 2:
            self.symbol_confidence = np.array([], dtype=np.float32)
            return np.array([], dtype=np.uint8)
        
        # Normalize samples to prevent overflow
        sample_power = np.abs(samples)
        max_power = np.max(sample_power)
        if max_power > 0:
            samples = samples / max_power
        
        # Differential detection: phase difference between consecutive symbols
        diff = samples[1:] * np.conj(samples[:-1])
        phase_diff = np.arctan2(np.imag(diff), np.real(diff))
        
        # TETRA π/4-DQPSK uses 8 constellation points at multiples of π/4
        # Phase transitions are: ±π/4, ±3π/4
        # Mapping to bits (MSB, LSB) for symbols_to_bits (val >> 1, val & 1):
        # +π/4  -> Bits (0,0) -> Symbol 0
        # +3π/4 -> Bits (0,1) -> Symbol 1
        # -π/4  -> Bits (1,0) -> Symbol 2
        # -3π/4 -> Bits (1,1) -> Symbol 3
        ideal_angles = np.array([np.pi/4, 3*np.pi/4, -np.pi/4, -3*np.pi/4])
        diffs = np.abs(np.angle(np.exp(1j * (phase_diff[:, None] - ideal_angles[None, :]))))
        closest_idx = np.argmin(diffs, axis=1)
        symbols = closest_idx.astype(np.uint8)

        # Confidence: 1.0 when exactly on symbol, 0 at decision boundary
        best_diff = diffs[np.arange(len(closest_idx)), closest_idx]
        confidences = np.clip(1.0 - (best_diff / (np.pi / 4)), 0.0, 1.0)
        
        self.symbol_confidence = np.asarray(confidences, dtype=np.float32)
        return symbols
    
    def extract_symbols(self, samples, sample_rate=None):
        """
        Extract symbols from samples at symbol rate with simple timing recovery.
        
        Args:
            samples: Input samples
            sample_rate: Sample rate in Hz (optional, defaults to self.sample_rate)
            
        Returns:
            Symbol stream (complex samples at symbol rate)
        """
        if len(samples) == 0:
            return np.array([], dtype=complex)
        
        fs = sample_rate if sample_rate is not None else self.sample_rate
        samples_per_symbol = int(fs / self.symbol_rate)
        
        # Downsample to symbol rate using decimation
        if samples_per_symbol > 1:
            # Simple timing recovery: Find the phase with maximum average power
            # This helps align with the symbol centers (RRC pulse peaks)
            best_phase = 0
            max_power = -1
            
            # Check a few phases to find the best alignment
            # We don't need to check every sample, just enough to find the peak
            step = max(1, samples_per_symbol // 8)
            
            for phase in range(0, samples_per_symbol, step):
                # Extract symbols at this phase
                num_symbols = (len(samples) - phase) // samples_per_symbol
                if num_symbols <= 0:
                    continue
                    
                indices = phase + np.arange(num_symbols) * samples_per_symbol
                phase_samples = samples[indices]
                
                # Calculate average power for this phase
                power = np.mean(np.abs(phase_samples)**2)
                
                if power > max_power:
                    max_power = power
                    best_phase = phase
            
            # Extract using the best phase
            num_symbols = (len(samples) - best_phase) // samples_per_symbol
            indices = best_phase + np.arange(num_symbols) * samples_per_symbol
            symbols = samples[indices]
        else:
            symbols = samples
        
        return symbols
    
    def process(self, samples, freq_offset=0):
        """
        Complete signal processing pipeline for TETRA demodulation.
        
        Processing steps:
        1. Decimation (if sample rate is high)
        2. Frequency offset correction (if needed)
        3. Bandpass filtering to isolate TETRA channel (25 kHz bandwidth)
        4. Symbol extraction at 18 kHz symbol rate
        5. π/4-DQPSK differential demodulation
        
        Args:
            samples: Raw IQ samples
            freq_offset: Frequency offset correction in Hz
            
        Returns:
            Demodulated symbols (0-3 representing bit pairs)
        """
        if len(samples) == 0:
            self.symbols = np.array([], dtype=complex)
            return np.array([], dtype=np.uint8)
            
        # Handle high sample rates by resampling/decimating first
        # Target a multiple of the symbol rate for cleaner timing recovery.
        target_rate = 288000  # 16 * 18 kHz
        current_rate = self.sample_rate

        if current_rate > target_rate * 1.5:
            ratio = current_rate / target_rate
            if abs(ratio - round(ratio)) < 1e-3:
                decimation_factor = int(round(ratio))
                if decimation_factor > 1:
                    try:
                        if scipy_signal is not None:
                            samples = scipy_signal.decimate(samples, decimation_factor)
                        else:
                            cutoff = 0.45 * target_rate
                            samples = self._fir_filter(samples, cutoff, current_rate)
                            samples = samples[::decimation_factor]
                        current_rate = current_rate / decimation_factor
                    except Exception as e:
                        logger.warning(f"Decimation failed: {e}")
            else:
                try:
                    samples = self.resample(samples, target_rate)
                    current_rate = target_rate
                except Exception as e:
                    logger.warning(f"Resample failed: {e}")
        
        # Apply frequency correction if needed
        if freq_offset != 0:
            samples = self.frequency_shift(samples, freq_offset, sample_rate=current_rate)
        
        # Filter signal to isolate TETRA channel (25 kHz bandwidth)
        filtered = self.filter_signal(samples, bandwidth=25000, sample_rate=current_rate)
        
        # Extract symbols at symbol rate (18 kHz)
        symbols = self.extract_symbols(filtered, sample_rate=current_rate)
        self.symbols = symbols  # Store for voice extraction
        
        # Demodulate using π/4-DQPSK
        demodulated = self.demodulate_dqpsk(symbols)
        
        return demodulated

    def _fir_filter(self, samples, cutoff_hz, sample_rate):
        """Simple FIR low-pass filter fallback when SciPy is unavailable."""
        if len(samples) == 0:
            return samples
        nyquist = sample_rate / 2
        cutoff = min(0.99 * nyquist, max(1.0, cutoff_hz))
        norm = cutoff / nyquist
        numtaps = 101
        n = np.arange(numtaps) - (numtaps - 1) / 2
        h = 2 * norm * np.sinc(2 * norm * n)
        window = np.hamming(numtaps)
        h *= window
        h /= np.sum(h)
        return np.convolve(samples, h, mode="same")
