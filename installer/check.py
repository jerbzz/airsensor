"""Verify dependencies and configuration under the service account."""
# pylint: disable=unused-import
import os
import sys

import paho.mqtt.client
from bme280 import BME280
from ltr559 import LTR559
from smbus2 import SMBus
from ads1015 import ADS1015
from gpiod import LineSettings
from gpiod.line import Direction, Value
from gpiodevice import get_pin

import airsensor.application
from airsensor.settings import ConfigError, load_config

try:
    config = load_config(sys.argv[1]) if len(sys.argv) > 1 else load_config()
except ConfigError as error:
    sys.exit(str(error))
if config['scd41']['enabled']:
    from scd4x import SCD4X
if config['pms5003']['enabled']:
    from pms5003 import PMS5003, ReadTimeoutError, SerialTimeoutError
    port = config['pms5003']['serialport']
    if not os.access(port, os.R_OK | os.W_OK):
        print(f'Warning: {port} inaccessible. Check UART in raspi-config and reboot.')
