#!/usr/bin/env python3
"""
Prueba mínima para detectar/conectar 1 sensor inercial MetaWear por Bluetooth.

Uso recomendado:
    python "Codigo IMU/detectar_metawear.py" --mac D2:01:36:F4:1C:0D

También puedes usar un sensor conocido por número:
    python "Codigo IMU/detectar_metawear.py" --sensor 2

Si Windows no encuentra la MAC directa, escanea BLE y conecta desde el escaneo:
    python "Codigo IMU/detectar_metawear.py" --scan

Este script NO configura streaming ni 500 Hz todavía. Solo verifica que Python,
Bluetooth y la librería de MetaWear puedan conectarse a 1 dispositivo.
"""

from __future__ import annotations

import argparse
import sys
from threading import Event
from time import perf_counter, sleep

try:
    from mbientlab.metawear import MetaWear, libmetawear
    from mbientlab.warble import BleScanner
except ImportError as exc:
    print("ERROR: No se pudo importar mbientlab.metawear / mbientlab.warble.")
    print("Activa el entorno virtual e instala requirements.txt.")
    print("Versión usada en este proyecto: pip install metawear==1.0.8")
    raise SystemExit(1) from exc


SENSORES_CONOCIDOS = {
    1: "F4:BA:51:6A:12:47",
    2: "D2:01:36:F4:1C:0D",
    3: "F3:6D:6A:5B:09:E6",
    4: "CC:B0:43:8F:DA:61",
    5: "FE:0F:4A:33:5F:99",
}


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Detecta/conecta 1 dispositivo MetaWear por MAC."
    )
    parser.add_argument(
        "--mac",
        help="MAC Bluetooth del MetaWear, ej: D2:01:36:F4:1C:0D",
    )
    parser.add_argument(
        "--sensor",
        type=int,
        choices=sorted(SENSORES_CONOCIDOS),
        help="Número de sensor conocido definido en el script.",
    )
    parser.add_argument(
        "--listar",
        action="store_true",
        help="Muestra las MAC conocidas y sale.",
    )
    parser.add_argument(
        "--scan",
        action="store_true",
        help="Escanea dispositivos BLE MetaWear/Meta y conecta al primero encontrado o a la MAC indicada.",
    )
    parser.add_argument(
        "--scan-seconds",
        type=float,
        default=10.0,
        help="Segundos de escaneo BLE cuando se usa --scan. Por defecto: 10.",
    )
    return parser.parse_args()


def listar_sensores() -> None:
    print("Sensores conocidos:")
    for numero, mac in SENSORES_CONOCIDOS.items():
        print(f"  {numero}: {mac}")


def resolver_mac(args: argparse.Namespace) -> str | None:
    if args.mac:
        return args.mac.strip().upper()
    if args.sensor:
        return SENSORES_CONOCIDOS[args.sensor]
    return None


def escanear_dispositivos(seconds: float) -> dict[str, str]:
    """Escanea BLE y devuelve {mac: nombre}."""
    devices: dict[str, str] = {}

    def handler(result) -> None:
        name = result.name or "Sin nombre"
        devices[result.mac.upper()] = name

    print(f"Escaneando BLE durante {seconds:.1f} s...")
    BleScanner.set_handler(handler)
    BleScanner.start()
    sleep(seconds)
    BleScanner.stop()
    return devices


def elegir_mac_desde_scan(devices: dict[str, str], mac_objetivo: str | None) -> str:
    if not devices:
        raise RuntimeError("No se detectó ningún dispositivo BLE durante el escaneo.")

    print("Dispositivos BLE detectados:")
    for index, (mac, name) in enumerate(devices.items(), start=1):
        print(f"  {index}. {mac} ({name})")

    if mac_objetivo:
        if mac_objetivo in devices:
            return mac_objetivo
        raise RuntimeError(f"La MAC objetivo {mac_objetivo} no apareció en el escaneo BLE.")

    candidatos = [
        mac for mac, name in devices.items()
        if "meta" in name.lower() or "wear" in name.lower()
    ]
    if candidatos:
        return candidatos[0]

    if len(devices) == 1:
        return next(iter(devices))

    raise RuntimeError(
        "Se detectaron varios BLE pero ninguno parece MetaWear. "
        "Ejecuta otra vez indicando --mac con la dirección correcta."
    )


def desconectar_seguro(device: MetaWear) -> None:
    """Solicita desconexión BLE y espera confirmación del callback."""
    disconnected = Event()

    def on_disconnect(*_args) -> None:
        disconnected.set()

    device.on_disconnect = on_disconnect
    libmetawear.mbl_mw_debug_disconnect(device.board)

    if not disconnected.wait(timeout=10):
        print("ADVERTENCIA: no se recibió confirmación de desconexión en 10 s.")


def main() -> int:
    args = parse_args()
    if args.listar:
        listar_sensores()
        return 0

    mac = resolver_mac(args)
    if args.scan:
        try:
            devices = escanear_dispositivos(args.scan_seconds)
            mac = elegir_mac_desde_scan(devices, mac)
            print(f"Usando dispositivo detectado por escaneo: {mac} ({devices.get(mac, 'Sin nombre')})")
        except Exception as exc:
            print("ERROR: no se pudo elegir un MetaWear desde el escaneo BLE.")
            print(f"Detalle: {exc}")
            return 2

    if not mac:
        listar_sensores()
        print("\nIndica --sensor, --mac o usa --scan.")
        return 2

    print(f"Probando conexión con MetaWear: {mac}")
    print("Asegúrate de que el sensor esté encendido, cerca del PC y no conectado a otra app.")

    device = MetaWear(mac)
    connected = False
    start = perf_counter()

    try:
        device.connect()
        connected = True
        elapsed = perf_counter() - start
        print("OK: MetaWear detectado y conectado.")
        print(f"Dirección conectada: {device.address}")
        print(f"Información del dispositivo: {device.info}")
        print(f"Tiempo de conexión: {elapsed:.2f} s")
        return 0
    except Exception as exc:  # La librería puede lanzar excepciones BLE variadas según SO/adaptador.
        print("ERROR: no se pudo conectar al MetaWear.")
        print(f"Detalle: {exc}")
        print("Sugerencia: prueba con --scan para conectar usando el dispositivo descubierto por Windows/BLE.")
        return 2
    finally:
        if connected:
            try:
                print("Desconectando...")
                desconectar_seguro(device)
                print("Desconexión finalizada.")
            except Exception as exc:
                print(f"ADVERTENCIA: error al desconectar: {exc}")


if __name__ == "__main__":
    sys.exit(main())
