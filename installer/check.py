"""Verify dependencies and configuration under the service account."""
# pylint: disable=unused-import,wrong-import-position
import os
import sys
import yaml
import paho.mqtt.client
from bme280 import BME280
from ltr559 import LTR559
from smbus2 import SMBus
from ads1015 import ADS1015
from gpiod import LineSettings
from gpiod.line import Direction, Value
from gpiodevice import get_pin
sys.path.insert(0, 'src')
import main  # pylint: disable=import-error

try:
    with open('config/config.yaml', encoding='utf-8') as file:
        config = yaml.safe_load(file)
    if config['general']['update_interval'] <= 0 or config['display']['cycle_time'] <= 0:
        sys.exit('The update and display intervals must be positive.')
    for section in ('display', 'mqtt', 'scd41', 'pms5003'):
        if not isinstance(config[section]['enabled'], bool):
            sys.exit(f'Set {section}.enabled to true or false.')
except (yaml.YAMLError, KeyError, TypeError):
    sys.exit('Check /etc/airsensor/config.yaml for invalid YAML or missing settings.')
if config['scd41']['enabled']:
    from scd4x import SCD4X
if config['pms5003']['enabled']:
    from pms5003 import PMS5003, ReadTimeoutError, SerialTimeoutError
    port = config['pms5003'].get('serialport', '/dev/ttyS0')
    if not os.access(port, os.R_OK | os.W_OK):
        print(f'Warning: {port} inaccessible. Check UART in raspi-config and reboot.')
