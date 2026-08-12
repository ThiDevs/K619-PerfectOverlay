"""Low-latency Windows system-audio spectrum capture for the K619 overlay."""

from __future__ import annotations

import logging
import threading

import numpy as np
import soundcard as sc


class AudioSpectrumCapture:
    """Capture the default Windows output through WASAPI loopback."""

    def __init__(
        self,
        *,
        band_count: int,
        sample_rate: int = 48_000,
        block_size: int = 2_048,
        minimum_frequency: float = 45.0,
        maximum_frequency: float = 16_000.0,
        floor_db: float = -58.0,
        ceiling_db: float = -16.0,
        noise_gate_db: float = -60.0,
        bass_equalization_db: float = -10.0,
        treble_equalization_db: float = 14.0,
        sensitivity: float = 1.15,
        attack: float = 0.72,
        release: float = 0.22,
        directional_floor_db: float = -55.0,
        directional_ceiling_db: float = -12.0,
        directional_sensitivity: float = 1.25,
        directional_attack: float = 0.86,
        directional_release: float = 0.14,
    ):
        self.band_count = max(4, int(band_count))
        self.sample_rate = max(8_000, int(sample_rate))
        self.block_size = max(256, int(block_size))
        self.minimum_frequency = max(20.0, float(minimum_frequency))
        nyquist = self.sample_rate / 2.0
        self.maximum_frequency = min(nyquist * 0.95, float(maximum_frequency))
        self.floor_db = float(floor_db)
        self.ceiling_db = max(self.floor_db + 6.0, float(ceiling_db))
        self.noise_gate_db = float(noise_gate_db)
        self.bass_equalization_db = float(bass_equalization_db)
        self.treble_equalization_db = float(treble_equalization_db)
        self.sensitivity = max(0.1, float(sensitivity))
        self.attack = max(0.01, min(1.0, float(attack)))
        self.release = max(0.01, min(1.0, float(release)))
        self.directional_floor_db = float(directional_floor_db)
        self.directional_ceiling_db = max(
            self.directional_floor_db + 6.0,
            float(directional_ceiling_db),
        )
        self.directional_sensitivity = max(0.1, float(directional_sensitivity))
        self.directional_attack = max(0.01, min(1.0, float(directional_attack)))
        self.directional_release = max(0.01, min(1.0, float(directional_release)))

        self.stop_event = threading.Event()
        self.ready_event = threading.Event()
        self.thread: threading.Thread | None = None
        self.lock = threading.Lock()
        self._levels = np.zeros(self.band_count, dtype=np.float32)
        self._directional_levels = np.zeros(2, dtype=np.float32)
        self.last_error: Exception | None = None
        self.device_name = ""
        self._loopback = None

        self._window = np.hanning(self.block_size).astype(np.float32)
        self._window_scale = max(1.0, float(self._window.sum()) / 2.0)
        frequencies = np.fft.rfftfreq(self.block_size, 1.0 / self.sample_rate)
        edges = np.geomspace(
            self.minimum_frequency,
            self.maximum_frequency,
            self.band_count + 1,
        )
        self._band_indices = [
            np.flatnonzero((frequencies >= edges[index]) & (frequencies < edges[index + 1]))
            for index in range(self.band_count)
        ]
        # The bands are logarithmically spaced, so a linear dB ramp here is a
        # perceptual spectral tilt: tame bass on the left and progressively
        # recover the naturally lower energy of treble on the right.
        self._band_equalization_db = np.linspace(
            self.bass_equalization_db,
            self.treble_equalization_db,
            self.band_count,
            dtype=np.float32,
        )

    def _resolve_loopback(self):
        speaker = sc.default_speaker()
        if speaker is None:
            raise RuntimeError("O Windows não informou um dispositivo de saída de áudio padrão")
        loopback = sc.get_microphone(speaker.id, include_loopback=True)
        if loopback is None or not loopback.isloopback:
            raise RuntimeError(f"Não foi possível abrir o loopback de {speaker.name}")
        self.device_name = loopback.name
        return loopback

    def start(self) -> None:
        if self.thread is not None and self.thread.is_alive():
            return
        self._loopback = self._resolve_loopback()
        self.stop_event.clear()
        self.ready_event.clear()
        self.last_error = None
        self.thread = threading.Thread(
            target=self._run,
            name="K619AudioSpectrum",
            daemon=True,
        )
        self.thread.start()
        if not self.ready_event.wait(timeout=2.0):
            self.stop()
            raise RuntimeError("A captura de áudio do Windows não respondeu em 2 segundos")
        if self.last_error is not None:
            error = self.last_error
            self.stop()
            raise RuntimeError(f"A captura de áudio do Windows falhou: {error}") from error

    def stop(self) -> None:
        self.stop_event.set()
        if self.thread is not None and self.thread.is_alive():
            self.thread.join(timeout=2.0)
        self.thread = None
        self._loopback = None
        with self.lock:
            self._levels.fill(0.0)
            self._directional_levels.fill(0.0)

    def levels(self) -> tuple[float, ...]:
        with self.lock:
            return tuple(float(level) for level in self._levels)

    def directional_levels(self) -> tuple[float, float]:
        with self.lock:
            return float(self._directional_levels[0]), float(self._directional_levels[1])

    @staticmethod
    def _strongest_channel_amplitude(data: np.ndarray, indices: list[int]) -> float:
        valid_indices = [index for index in indices if index < data.shape[1]]
        if not valid_indices:
            return 0.0
        powers = np.mean(np.square(data[:, valid_indices]), axis=0)
        return float(np.sqrt(np.max(powers)))

    def _update_directional_levels(self, data: np.ndarray) -> None:
        if data.ndim == 1:
            data = data.reshape(-1, 1)
        channel_count = data.shape[1]
        if channel_count == 1:
            amplitude = self._strongest_channel_amplitude(data, [0])
            amplitudes = np.asarray((amplitude, amplitude), dtype=np.float32)
        else:
            # Standard Windows/WASAPI order for 5.1 and 7.1:
            # FL, FR, FC, LFE, BL, BR, SL, SR. Center and bass information is
            # shared by both sides, while side/rear channels retain direction.
            left = self._strongest_channel_amplitude(data, [0, 4, 6])
            right = self._strongest_channel_amplitude(data, [1, 5, 7])
            center = self._strongest_channel_amplitude(data, [2, 3]) * 0.72
            amplitudes = np.asarray((max(left, center), max(right, center)), dtype=np.float32)

        targets = np.zeros(2, dtype=np.float32)
        dynamic_range = self.directional_ceiling_db - self.directional_floor_db
        for index, amplitude in enumerate(amplitudes):
            decibels = 20.0 * np.log10(max(1e-8, float(amplitude)))
            targets[index] = np.clip(
                ((decibels - self.directional_floor_db) / dynamic_range)
                * self.directional_sensitivity,
                0.0,
                1.0,
            )

        with self.lock:
            coefficients = np.where(
                targets > self._directional_levels,
                self.directional_attack,
                self.directional_release,
            )
            self._directional_levels += (
                targets - self._directional_levels
            ) * coefficients

    def process_samples(self, samples: np.ndarray) -> tuple[float, ...]:
        """Convert a frames-by-channels block into smoothed logarithmic bands."""
        data = np.asarray(samples, dtype=np.float32)
        self._update_directional_levels(data)
        if data.ndim == 2:
            # Some virtual devices expose 8 channels while the desktop mix is
            # present only in the front pair. Selecting the strongest channel
            # avoids diluting that signal with six silent channels.
            channel_energy = np.mean(np.square(data), axis=0)
            mono = data[:, int(np.argmax(channel_energy))]
        else:
            mono = data.reshape(-1)

        if mono.size < self.block_size:
            mono = np.pad(mono, (0, self.block_size - mono.size))
        elif mono.size > self.block_size:
            mono = mono[-self.block_size :]

        spectrum = np.abs(np.fft.rfft(mono * self._window)) / self._window_scale
        targets = np.zeros(self.band_count, dtype=np.float32)
        dynamic_range = self.ceiling_db - self.floor_db
        for index, indices in enumerate(self._band_indices):
            if indices.size == 0:
                continue
            # Logarithmic high-frequency bands contain many more FFT bins than
            # bass bands. Averaging all bins would dilute a clear treble peak,
            # so use the dominant component consistently for every band.
            magnitude = float(np.max(spectrum[indices]))
            decibels = 20.0 * np.log10(max(1e-8, magnitude))
            if decibels < self.noise_gate_db:
                continue
            decibels += float(self._band_equalization_db[index])
            targets[index] = np.clip(
                ((decibels - self.floor_db) / dynamic_range) * self.sensitivity,
                0.0,
                1.0,
            )

        with self.lock:
            coefficients = np.where(targets > self._levels, self.attack, self.release)
            self._levels += (targets - self._levels) * coefficients
            return tuple(float(level) for level in self._levels)

    def _run(self) -> None:
        try:
            with self._loopback.recorder(
                samplerate=self.sample_rate,
                blocksize=self.block_size,
            ) as recorder:
                self.ready_event.set()
                while not self.stop_event.is_set():
                    samples = recorder.record(numframes=self.block_size)
                    self.process_samples(samples)
        except Exception as error:
            self.last_error = error
            self.ready_event.set()
            logging.exception("System audio loopback capture failed")
            self.stop_event.set()
