# csv2xle: Solinst Levelogger CSV to XLE converter

Converts Solinst Levelogger CSV exports back to `.xle` files, so they can be opened in the Levelogger software (for example Data Wizard for barometric compensation) when the original `.xle` files are gone.

## Windows program

1. Download **csv2xle.exe** from [Releases](../../releases/latest).
2. Double-click it and click **Choose CSV files...** to pick the CSV files (the loggers and the Barologger).
3. Click **Convert**. The `.xle` files are saved to an `xle` folder next to the CSV files, or to the folder you choose.

Windows may warn about an unknown program. Click *More info → Run anyway*.

## With Python

```
python csv2xle.py                          # opens the window
python csv2xle.py a.csv b.csv -o out       # command line, -f replaces existing files
python csv2xle.py *.csv -o out             # all CSV files of the folder
```

Only standard Python 3 is needed (no extra packages). The exit code is 1 if any file was not converted.

To run the tests: `python -m unittest discover -s tests`.

## What it does

- Reads the CSV header (serial number, project ID, location, channels, units, offset) and the data.
- Writes the `.xle` in the layout of Levelogger software 4.6.2, with the same values as the CSV (no rounding).
- Also reads CSV files saved again in Excel, with commas or with semicolons and decimal commas.
- Reads dates like `6/3/2026`, `03/06/2026` (day first is detected when a day is over 12) and `2026/06/03`, and times with or without AM/PM. If a day-first file has no day over 12, tick **Day first** in the window or add `--day-first` on the command line.
- The logger type and model are not in the CSV, so they are set from the channels:

  | Channels | Type | Model |
  |---|---|---|
  | level, temperature, conductivity (LTC) | L5_LTC | M5/C80 |
  | level in kPa / psi / mbar (Barologger) | L5_LT | M1.5 |
  | level, temperature | L5_LT | M5 |

  If your logger is different, type its type and model in the window (`--type`, `--model` on the command line). You can copy them from any original `.xle` of that logger.

Check: a real LTC logger's CSV export converted back gives the same 3874 records as the original `.xle` from that logger.

## License

[MIT](LICENSE)

Created by [Nail Beisekenov](https://nailbeisekenov.com).
