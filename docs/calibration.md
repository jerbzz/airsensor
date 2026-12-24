# Calibration log

## 23 December 2026 · Home Assistant recorder · GMT

For 21–22 December, 47 matching hourly means were available out of 48
(the final hour was missing). Subtracting BME280 from SCD41 in each hour
gave a median difference of **+1.26 °C** (range +0.57 to +2.66 °C)
and **+22.71 percentage points RH** (+19.59 to +24.71). These compare
the two deployed sensors. Neither is an independent reference.

The table uses the last recorded state at each time. Resistances are in kΩ.
The first two rows follow the RC1 power cycle. The remaining rows follow
the stable upgrade at 01:06:21. A power cycle of a warm board may leave
residual heat.

| GMT | SCD41 °C / %RH | BME280 °C / %RH | Oxidising | Reducing | NH3 |
| --- | --- | --- | ---: | ---: | ---: |
| 00:32 | settling | 20.25 / 30.71 | 17.33 | 157.15 | 67.45 |
| 00:39 | 21.18 / 54.02 | 20.45 / 30.34 | 79.09 | 162.44 | 128.99 |
| 01:06:52 | settling | 13.84 / 42.79 | 18.67 | 191.39 | 55.59 |
| 01:10 | 19.58 / 57.04 | 13.86 / 42.64 | 45.82 | 178.22 | 79.09 |
| 01:25 | 19.31 / 57.43 | 14.08 / 41.98 | 65.98 | 196.46 | 107.83 |
| 01:45 | 19.54 / 56.48 | 14.27 / 40.94 | 77.33 | 188.44 | 119.00 |
| 01:59:59 | 19.37 / 56.74 | 14.13 / 41.23 | 82.43 | 180.92 | 123.07 |
| 02:06:59 | 18.89 / 57.47 | 13.12 / 43.48 | 84.64 | 181.84 | 126.25 |

### Board moved away from the Pi

The owner moved the Enviro+ further from the Pi at about 01:00.
The device was unavailable from 00:39:08 until the first onboard
readings at 00:57:33. Treat this as a likely changeover window, with
the exact time uncertain. Keep the two mounting arrangements separate.

For the 50 minute-end snapshots from 01:10:59 to 01:59:59, the median
SCD41 minus BME280 difference was **+5.25 °C** (4.45 to 5.52) and
**+15.45 percentage points RH** (14.89 to 16.33). Reduced Pi heating
could leave the old BME280 correction too large. These data alone cannot
separate the effect of the move from differences in airflow or warm-up.

The temperature gap was already large at 01:03:49
(19.30 vs 13.68 °C), before the stable upgrade. Check placement, airflow,
heater state and installed offsets before adjusting anything. In the BME280
driver the software offset affects temperature alone. The humidity value
comes directly from the driver. Changing that offset cannot fix reported RH.

Oxidising resistance rose another 6.6% from 01:45 to 01:59:59. The reducing
channel changed direction. Avoid a fixed baseline or a single warm-up time
from these runs. Repeat with the same placement and log ambient conditions,
time since power-on, time since restart and heater state. Compare consecutive
10-minute medians and their spread across repeated runs.

### Next comparison

Neither previous reference was beside the board during this run. Use the
indoor reference first. Place it at sensor height in the same air, away
from exhaust and direct heat, and note when it arrives. Leave the assembly
unchanged. Exclude the transition and wait for readings to stabilise.
Compare at least an hour of matched five-minute windows, then repeat at
another room temperature. Check reference update times before carrying
values forward. Exclude restarts and unavailable periods.

For a sensor that subtracts its offset, the candidate offset is its installed
offset plus the median of (reported temperature minus reference temperature).
Verify the result independently before adopting it. Recheck humidity at
the new placement. An uncalibrated household meter is a comparison instrument.

### Reliability alongside calibration

At 01:03:28–29 the onboard readings became unknown and SCD41 readings
became unavailable. Both recovered by 01:03:49. Check the journal around
that time before attributing the event to hardware. After all 13 entities
recovered at 01:09:51, none entered unknown or unavailable through 02:07.
Recorder history can omit repeated values, so it cannot prove every report
arrived. No failures were induced for this review.

## 23–24 December 2026 · Overnight comparison · GMT

During the `1c7677e` trial from 22:42:37 to 07:54:00, the SONOFF SNZB-02B
Garage sensor was beside the Pi. Each recorded SONOFF change was paired
with the median of the preceding five minutes of recorded Airsensor values.
The table gives the median difference across those comparisons,
calculated as Airsensor minus SONOFF. The initial snapshot was excluded.

| Measurement | SONOFF changes | SCD41 | BME280 |
| --- | ---: | ---: | ---: |
| Temperature | 26 | −0.79 °C | −8.99 °C |
| Relative humidity | 32 | +3.72 percentage points | −3.43 percentage points |

The differences describe this placement. The SONOFF was beside the Pi,
and the Enviro+ had been moved away from the Pi. Check installed offsets
and repeat with the sensors in the same air before adjusting calibration.
