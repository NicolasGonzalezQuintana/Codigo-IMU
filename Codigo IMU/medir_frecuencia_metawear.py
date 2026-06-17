#!/usr/bin/env python3
"""
Mide la frecuencia real de muestras de acelerómetro de 1 MetaWear.

Ejemplos:
    python "Codigo IMU/medir_frecuencia_metawear.py" --scan
    python "Codigo IMU/medir_frecuencia_metawear.py" --mac F8:35:3B:A4:D5:B3
    python "Codigo IMU/medir_frecuencia_metawear.py" --scan --duration 15 --target-hz 800

Nota: MetaWear no ofrece exactamente 500 Hz en los ODR Bosch/BMI típicos.
Para evaluar si supera 500 Hz reales, este script usa por defecto ODR 800 Hz.
"""

from __future__ import annotations

import argparse
import sys
from collections import defaultdict
from dataclasses import dataclass, field
from threading import Event, Lock
from time import perf_counter, sleep

try:
    from mbientlab.metawear import MetaWear, libmetawear, parse_value
    from mbientlab.metawear.cbindings import *  # noqa: F403 - API C oficial de MetaWear
    from mbientlab.warble import BleScanner
except ImportError as exc:
    print("ERROR: No se pudo importar la librería MetaWear.")
    print("Activa el entorno virtual: .\\.venv\\Scripts\\activate")
    print("Luego instala dependencias: pip install -r requirements.txt")
    raise SystemExit(1) from exc


SENSORES_CONOCIDOS = {
    1: "F4:BA:51:6A:12:47",
    2: "D2:01:36:F4:1C:0D",
    3: "F3:6D:6A:5B:09:E6",
    4: "CC:B0:43:8F:DA:61",
    5: "FE:0F:4A:33:5F:99",
}

ODR_VALIDOS = [100, 200, 400, 800, 1600]


@dataclass
class SampleStats:
    started_at: float | None = None
    last_at: float | None = None
    total: int = 0
    per_second: dict[int, int] = field(default_factory=lambda: defaultdict(int))
    first_values_to_print: int = 5
    lock: Lock = field(default_factory=Lock)

    def add_samples(self, values) -> None:
        if not isinstance(values, list):
            values = [values]

        now = perf_counter()
        with self.lock:
            if self.started_at is None:
                self.started_at = now
            self.last_at = now
            elapsed_second = int(now - self.started_at)

            for value in values:
                self.total += 1
                self.per_second[elapsed_second] += 1

                if self.total <= self.first_values_to_print:
                    print(f"Muestra {self.total}: {value}")

    def summary(self) -> tuple[float, float, int, int]:
        with self.lock:
            if self.started_at is None or self.last_at is None:
                return 0.0, 0.0, 0, 0
            elapsed = max(self.last_at - self.started_at, 1e-9)
            avg_hz = self.total / elapsed
            complete_seconds = [
                count for second, count in self.per_second.items()
                if second < int(elapsed)
            ]
            min_hz = min(complete_seconds) if complete_seconds else 0
            max_hz = max(complete_seconds) if complete_seconds else 0
            return elapsed, avg_hz, min_hz, max_hz


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Mide Hz reales de acelerómetro en 1 MetaWear."
    )
    parser.add_argument("--mac", help="MAC Bluetooth del MetaWear.")
    parser.add_argument(
        "--sensor",
        type=int,
        choices=sorted(SENSORES_CONOCIDOS),
        help="Número de sensor conocido.",
    )
    parser.add_argument(
        "--scan",
        action="store_true",
        help="Escanea BLE y conecta al MetaWear detectado.",
    )
    parser.add_argument(
        "--scan-seconds",
        type=float,
        default=10.0,
        help="Duración del escaneo BLE. Por defecto: 10.",
    )
    parser.add_argument(
        "--duration",
        type=float,
        default=10.0,
        help="Segundos de medición. Por defecto: 10.",
    )
    parser.add_argument(
        "--target-hz",
        type=int,
        choices=ODR_VALIDOS,
        default=800,
        help="ODR objetivo del acelerómetro. Por defecto: 800 para probar >500 Hz.",
    )
    parser.add_argument(
        "--range-g",
        type=int,
        choices=[2, 4, 8, 16],
        default=8,
        help="Rango del acelerómetro en g. Por defecto: 8.",
    )
    parser.add_argument(
        "--packed",
        action="store_true",
        help="Usa señal packed/high-throughput para enviar varias muestras por paquete BLE.",
    )
    parser.add_argument(
        "--packed-elements",
        type=int,
        default=3,
        help="Cantidad esperada de muestras por paquete packed. Por defecto: 3.",
    )
    return parser.parse_args()


def resolver_mac(args: argparse.Namespace) -> str | None:
    if args.mac:
        return args.mac.strip().upper()
    if args.sensor:
        return SENSORES_CONOCIDOS[args.sensor]
    return None


def escanear_dispositivos(seconds: float) -> dict[str, str]:
    devices: dict[str, str] = {}

    def handler(result) -> None:
        devices[result.mac.upper()] = result.name or "Sin nombre"

    print(f"Escaneando BLE durante {seconds:.1f} s...")
    BleScanner.set_handler(handler)
    BleScanner.start()
    sleep(seconds)
    BleScanner.stop()
    return devices


def elegir_mac_desde_scan(devices: dict[str, str], mac_objetivo: str | None) -> str:
    if not devices:
        raise RuntimeError("No se detectó ningún dispositivo BLE.")

    print("Dispositivos BLE detectados:")
    for index, (mac, name) in enumerate(devices.items(), start=1):
        print(f"  {index}. {mac} ({name})")

    if mac_objetivo:
        if mac_objetivo in devices:
            return mac_objetivo
        raise RuntimeError(f"La MAC objetivo {mac_objetivo} no apareció en el escaneo.")

    candidatos = [
        mac for mac, name in devices.items()
        if "meta" in name.lower() or "wear" in name.lower()
    ]
    if candidatos:
        return candidatos[0]

    if len(devices) == 1:
        return next(iter(devices))

    raise RuntimeError("Hay varios BLE y ninguno parece MetaWear; indica --mac.")


def range_to_bosch(range_g: int) -> int:
    return {
        2: AccBoschRange._2G,   # noqa: F405
        4: AccBoschRange._4G,   # noqa: F405
        8: AccBoschRange._8G,   # noqa: F405
        16: AccBoschRange._16G, # noqa: F405
    }[range_g]


def configurar_acelerometro(board, target_hz: int, range_g: int) -> None:
    """Configura ODR/rango usando la API genérica disponible en metawear 1.0.8."""
    accepted_hz = libmetawear.mbl_mw_acc_set_odr(board, float(target_hz))
    accepted_range = libmetawear.mbl_mw_acc_set_range(board, float(range_g))
    libmetawear.mbl_mw_acc_write_acceleration_config(board)
    print(f"ODR aceptado por la placa: {accepted_hz:.3f} Hz")
    print(f"Rango aceptado por la placa: +/-{accepted_range:.1f}g")


def parsear_muestra(data, packed_elements: int):
    try:
        return parse_value(data)
    except RuntimeError as exc:
        if "DATA_ARRAY" not in str(exc):
            raise

    # Las señales packed llegan como DATA_ARRAY. En muchos MetaWear son 3 muestras
    # por paquete, pero dejamos fallback por si el firmware entrega otra cantidad.
    for n_elem in [packed_elements, 2, 3, 4, 5, 6, 7, 8, 9, 10]:
        try:
            return parse_value(data, n_elem=n_elem)
        except Exception:
            continue
    raise RuntimeError("No se pudo parsear paquete DATA_ARRAY packed.")


def obtener_signal_acelerometro(board, packed: bool):
    if packed:
        print("Usando señal packed de acelerómetro.")
        return libmetawear.mbl_mw_acc_get_packed_acceleration_data_signal(board)
    print("Usando señal normal de acelerómetro.")
    return libmetawear.mbl_mw_acc_get_acceleration_data_signal(board)


def desconectar(device: MetaWear) -> None:
    done = Event()

    def on_disconnect(*_args) -> None:
        done.set()

    device.on_disconnect = on_disconnect
    try:
        device.disconnect()
    except Exception:
        libmetawear.mbl_mw_debug_disconnect(device.board)
    done.wait(timeout=10)


def main() -> int:
    args = parse_args()
    mac = resolver_mac(args)

    if args.scan:
        try:
            devices = escanear_dispositivos(args.scan_seconds)
            mac = elegir_mac_desde_scan(devices, mac)
            print(f"Usando: {mac} ({devices.get(mac, 'Sin nombre')})")
        except Exception as exc:
            print("ERROR: no se pudo seleccionar dispositivo desde escaneo.")
            print(f"Detalle: {exc}")
            return 2

    if not mac:
        print("Indica --scan, --mac o --sensor.")
        return 2

    device = MetaWear(mac)
    stats = SampleStats()
    callback = FnVoid_VoidP_DataP(
        lambda ctx, data: stats.add_samples(parsear_muestra(data, args.packed_elements))
    )  # noqa: F405
    signal = None
    connected = False
    streaming = False

    try:
        print(f"Conectando a MetaWear {mac}...")
        device.connect()
        connected = True
        print(f"OK conectado: {device.address}")
        print(f"Info: {device.info}")

        print(f"Configurando acelerómetro: target={args.target_hz} Hz, rango=+/-{args.range_g}g")
        libmetawear.mbl_mw_settings_set_connection_parameters(device.board, 7.5, 7.5, 0, 6000)
        sleep(1.0)
        configurar_acelerometro(device.board, args.target_hz, args.range_g)

        signal = obtener_signal_acelerometro(device.board, args.packed)
        libmetawear.mbl_mw_datasignal_subscribe(signal, None, callback)
        libmetawear.mbl_mw_acc_enable_acceleration_sampling(device.board)
        libmetawear.mbl_mw_acc_start(device.board)
        streaming = True

        print(f"Midiendo durante {args.duration:.1f} s...")
        sleep(args.duration)

        elapsed, avg_hz, min_hz, max_hz = stats.summary()
        print("\nResultado")
        print(f"  Muestras totales: {stats.total}")
        print(f"  Tiempo efectivo:  {elapsed:.3f} s")
        print(f"  Frecuencia prom:  {avg_hz:.1f} Hz")
        print(f"  Min por segundo:  {min_hz} Hz")
        print(f"  Max por segundo:  {max_hz} Hz")
        return 0
    except KeyboardInterrupt:
        print("\nMedición interrumpida por usuario.")
        return 130
    except Exception as exc:
        print("ERROR durante la medición.")
        print(f"Detalle: {exc}")
        return 2
    finally:
        if connected:
            try:
                if streaming:
                    print("Deteniendo acelerómetro...")
                    libmetawear.mbl_mw_acc_stop(device.board)
                    libmetawear.mbl_mw_acc_disable_acceleration_sampling(device.board)
                if signal:
                    libmetawear.mbl_mw_datasignal_unsubscribe(signal)
            except Exception as exc:
                print(f"Aviso al detener streaming: {exc}")

            try:
                print("Desconectando...")
                desconectar(device)
                print("Desconexión finalizada.")
            except Exception as exc:
                print(f"Aviso al desconectar: {exc}")


if __name__ == "__main__":
    sys.exit(main())
