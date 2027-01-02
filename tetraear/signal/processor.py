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

        samples = np.asarray(samples, dtype=np.complex128)
        # Normalize samples to prevent overflow
        max_power = np.max(np.abs(samples))
        if max_power > 0:
            samples = samples / max_power

        # Differential detection: phase difference between consecutive symbols
        diff = samples[1:] * np.conj(samples[:-1])

        # Remove residual carrier frequency offset. For π/4-DQPSK the fourth
        # power of the differential phase removes the data modulation
        # (exp(j*4*±π/4) = exp(j*4*±3π/4) = -1), leaving -exp(j*4*δ).
        # The remaining multiple of π/2 is resolved by the decoder's
        # rotation search.
        mean_rot = np.mean(diff ** 4) if len(diff) > 0 else 0.0
        if abs(mean_rot) > 1e-12:
            delta = np.angle(-mean_rot) / 4.0
            diff = diff * np.exp(-1j * delta)

        phase_diff = np.angle(diff)

        # Map phase difference to TETRA symbol according to spec
        # Valid transitions: -3π/4, -π/4, +π/4, +3π/4
        # Mapping to bits (MSB, LSB) for symbols_to_bits (val >> 1, val & 1):
        # +π/4  -> Bits (0,0) -> Symbol 0
        # +3π/4 -> Bits (0,1) -> Symbol 1
        # -π/4  -> Bits (1,0) -> Symbol 2
        # -3π/4 -> Bits (1,1) -> Symbol 3
        # ETSI EN 300 392-2 Table 5.1: +π/4 -> 00, +3π/4 -> 01,
        # -π/4 -> 10, -3π/4 -> 11.
        ideal_angles = np.array([np.pi/4, 3*np.pi/4, -np.pi/4, -3*np.pi/4])
        diffs = np.abs(
            np.angle(np.exp(1j * (phase_diff[:, None] - ideal_angles[None, :])))
        )
        closest_idx = np.argmin(diffs, axis=1)
        symbols = closest_idx.astype(np.uint8)

        # Confidence: 1.0 when exactly on symbol, 0 at decision boundary
        best_diff = diffs[np.arange(len(closest_idx)), closest_idx]
        confidences = np.clip(1.0 - best_diff / (np.pi / 4), 0.0, 1.0)

        self.symbol_confidence = confidences.astype(np.float32)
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
        samples = np.asarray(samples)
        if samples.ndim == 0 or len(samples) < 2:
            return samples

        ratio = fs / self.symbol_rate
        sps = int(round(ratio))
        if abs(ratio - sps) <= 1e-3 and sps > 1 and len(samples) >= 2 * sps:
            # Oerder-Meyr timing estimation: the symbol clock appears at the
            # symbol rate in |x|^2, so its first Fourier coefficient gives the
            # fractional sampling instant.
            power = np.abs(samples) ** 2
            n = np.arange(len(power), dtype=np.float64)
            c1 = np.sum((power - power.mean()) * np.exp(-2j * np.pi * n / sps))
            tau = -np.angle(c1) * sps / (2 * np.pi)
            if tau < 0:
                tau += sps
            positions = np.arange(tau, len(samples) - 1, sps)
            if len(positions) > 0:
                i0 = np.floor(positions).astype(int)
                frac = positions - i0
                return samples[i0] * (1 - frac) + samples[i0 + 1] * frac

        # Fallback for non-integer samples-per-symbol rates: pick the phase
        # with the highest average power.
        samples_per_symbol = int(fs / self.symbol_rate)
        if samples_per_symbol <= 1:
            return samples

        best_phase = 0
        max_power = -1.0
        for phase in range(samples_per_symbol):
            num_symbols = (len(samples) - phase) // samples_per_symbol
            if num_symbols <= 0:
                continue
            indices = phase + np.arange(num_symbols) * samples_per_symbol
            power = float(np.mean(np.abs(samples[indices]) ** 2))
            if power > max_power:
                max_power = power
                best_phase = phase

        num_symbols = (len(samples) - best_phase) // samples_per_symbol
        indices = best_phase + np.arange(num_symbols) * samples_per_symbol
        return samples[indices]
    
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

        # Refine the carrier frequency before matched filtering: the AFC in
        # the UI is derived from a short FFT and can be off by a few kHz,
        # which would push part of the signal out of the RRC passband.
        residual_offset = self.estimate_frequency_offset(samples, current_rate)
        if abs(residual_offset) > 100:
            samples = self.frequency_shift(samples, residual_offset, sample_rate=current_rate)
        
        # Matched filter: root-raised-cosine (roll-off 0.35) at the TETRA
        # symbol rate, falling back to the channel low-pass filter when the
        # sample rate is not an integer multiple of the symbol rate.
        filtered = self.apply_matched_filter(samples, sample_rate=current_rate)
        if filtered is samples:
            filtered = self.filter_signal(samples, bandwidth=25000, sample_rate=current_rate)
        
        # Extract symbols at symbol rate (18 kHz)
        symbols = self.extract_symbols(filtered, sample_rate=current_rate)
        self.symbols = symbols  # Store for voice extraction
        
        # Demodulate using π/4-DQPSK
        demodulated = self.demodulate_dqpsk(symbols)
        
        return demodulated

    def estimate_frequency_offset(self, samples, sample_rate=None, max_offset=25000.0):
        """Estimate the spectral centre of the signal inside the TETRA channel.

        Returns the frequency offset in Hz that should be removed. Returns 0
        when no significant signal is present.
        """
        if samples is None or len(samples) < 64:
            return 0.0
        fs = sample_rate if sample_rate is not None else self.sample_rate
        n = min(len(samples), 16384)
        segment = np.asarray(samples[:n], dtype=np.complex128)
        window = np.hanning(n)
        spectrum = np.fft.fftshift(np.fft.fft(segment * window))
        power = np.abs(spectrum) ** 2
        freqs = np.fft.fftshift(np.fft.fftfreq(n, 1.0 / fs))
        band = np.abs(freqs) <= max_offset
        band_power = power[band]
        if band_power.size == 0:
            return 0.0
        noise = np.percentile(band_power, 20)
        weights = band_power - noise
        weights[weights < 0] = 0.0
        total = float(np.sum(weights))
        if total <= 0:
            return 0.0
        centroid = float(np.sum(freqs[band] * weights) / total)
        return centroid

    def apply_matched_filter(self, samples, sample_rate=None, alpha=0.35, span=8):
        """Apply a root-raised-cosine matched filter at the symbol rate."""
        fs = sample_rate if sample_rate is not None else self.sample_rate
        ratio = fs / self.symbol_rate
        sps = int(round(ratio))
        if len(samples) < 2 or sps < 2 or abs(ratio - sps) > 1e-3:
            return samples
        taps = self._rrc_taps(sps, alpha, span)
        if len(samples) < len(taps):
            return samples
        return np.convolve(samples, taps, mode="same")

    def _rrc_taps(self, sps, alpha=0.35, span=8):
        key = (sps, alpha, span)
        cache = getattr(self, "_rrc_tap_cache", None)
        if cache is not None and cache[0] == key:
            return cache[1]
        n = np.arange(-span * sps, span * sps + 1, dtype=np.float64)
        x = n / sps
        taps = np.empty_like(x)
        for i, xx in enumerate(x):
            if abs(xx) < 1e-12:
                taps[i] = 1.0
                continue
            num = np.sin(np.pi * xx * (1 - alpha)) + 4 * alpha * xx * np.cos(np.pi * xx * (1 + alpha))
            den = np.pi * xx * (1 - (4 * alpha * xx) ** 2)
            if abs(den) < 1e-12:
                taps[i] = 4 * alpha / np.pi
            else:
                taps[i] = num / den
        taps /= np.sqrt(np.sum(taps ** 2))
        self._rrc_tap_cache = (key, taps)
        return taps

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
