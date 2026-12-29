"""Run from the repository folder: python -m unittest discover -s tests"""
import contextlib
import io
import os
import tempfile
import unittest
import xml.etree.ElementTree as ET

import csv2xle

HEADER = """Serial_number:
2145678
Project ID:
Marsh
Location:
Site 1
LEVEL
UNIT: m
Offset: 0.000000 m
TEMPERATURE
UNIT: °C
CONDUCTIVITY
UNIT: µS/cm
"""
TABLE = """Date,Time,ms,LEVEL,TEMPERATURE,CONDUCTIVITY
6/3/2026,1:00:00 PM,0,1.2345,25.101,1000.5
6/3/2026,2:00:00 PM,0,1.2350,25.200,1001
"""


class Csv2xleTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = tmp.name

    def write(self, text, name="logger.csv", encoding="utf-8"):
        path = os.path.join(self.dir, name)
        with open(path, "w", encoding=encoding, newline="") as f:
            f.write(text)
        return path

    def xle(self, text, encoding="utf-8", **options):
        out, _ = csv2xle.convert(self.write(text, encoding=encoding), overwrite=True, **options)
        return ET.parse(out).getroot()

    def test_header_and_values(self):
        root = self.xle(HEADER + TABLE)
        self.assertEqual(root.findtext("Instrument_info/Serial_number"), "2145678")
        self.assertEqual(root.findtext("Instrument_info_data_header/Location"), "Site 1")
        self.assertEqual(root.findtext("Instrument_info_data_header/Sample_rate"), "360000")
        self.assertEqual(root.findtext("Ch2_data_header/Unit"), "°C")
        self.assertEqual(root.find("Ch1_data_header/Parameters/Offset").get("Val"), "0.0000")
        logs = root.findall("Data/Log")
        self.assertEqual([[c.text for c in log] for log in logs], [
            ["2026/06/03", "13:00:00", "0", "1.2345", "25.101", "1000.5"],
            ["2026/06/03", "14:00:00", "0", "1.2350", "25.200", "1001"],
        ])

    def test_windows_encoding(self):
        root = self.xle(HEADER + TABLE, encoding="cp1252")
        self.assertEqual(root.findtext("Ch3_data_header/Unit"), "µS/cm")

    def test_date_orders(self):
        def first(*dates):
            return csv2xle.parse_times(dates, ["13:00:00"] * len(dates))[0].strftime("%Y-%m-%d")
        self.assertEqual(first("6/3/2026"), "2026-06-03")
        self.assertEqual(first("03/06/2026", "13/06/2026"), "2026-06-03")
        self.assertEqual(first("2026/06/03"), "2026-06-03")

    def test_logger_from_channels(self):
        def guess(*channels):
            return csv2xle.guess_logger([{"name": n, "unit": u} for n, u in channels])
        self.assertEqual(guess(("LEVEL", "m"), ("TEMPERATURE", "°C"), ("CONDUCTIVITY", "µS/cm")), ("L5_LTC", "M5/C80"))
        self.assertEqual(guess(("LEVEL", "kPa"), ("TEMPERATURE", "°C")), ("L5_LT", "M1.5"))
        self.assertEqual(guess(("LEVEL", "m"), ("TEMPERATURE", "°C")), ("L5_LT", "M5"))

    def test_existing_file_is_kept(self):
        path = self.write(HEADER + TABLE)
        csv2xle.convert(path)
        with self.assertRaises(FileExistsError):
            csv2xle.convert(path)

    def cli(self, *args):
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()) as err:
            return csv2xle.cli(list(args)), err.getvalue()

    def test_exit_code(self):
        good, bad = self.write(HEADER + TABLE), self.write("not a logger file", "bad.csv")
        self.assertEqual(self.cli(good), (0, ""))
        code, err = self.cli("-f", good, bad)
        self.assertEqual(code, 1)
        self.assertIn("bad.csv: ERROR", err)
        self.assertEqual(self.cli(good)[0], 1)   # the .xle already exists

    def test_wildcards(self):
        a, b = self.write(HEADER + TABLE, "a.csv"), self.write(HEADER + TABLE, "b.csv")
        self.assertEqual(csv2xle.expand([os.path.join(self.dir, "*.csv")]), [a, b])
        self.assertEqual(csv2xle.expand([a, "missing-*.csv"]), [a, "missing-*.csv"])

    def test_day_first_option(self):
        text = HEADER + TABLE.replace("6/3/2026", "03/06/2026")
        self.assertEqual(self.xle(text).findtext("Data/Log/Date"), "2026/03/06")
        self.assertEqual(self.xle(text, day_first=True).findtext("Data/Log/Date"), "2026/06/03")

    def test_header_saved_by_excel(self):
        text = "".join(line + ",,,,,\n" for line in HEADER.splitlines()) + TABLE
        root = self.xle(text)
        self.assertEqual(root.findtext("Instrument_info/Serial_number"), "2145678")
        self.assertEqual(root.findtext("Ch1_data_header/Unit"), "m")
        self.assertIsNotNone(root.find("Ch1_data_header/Parameters/Offset"))

    def test_semicolons_and_decimal_commas(self):
        text = HEADER.replace("0.000000", "0,500000") + TABLE.replace(",", ";").replace(".", ",")
        root = self.xle(text)
        self.assertEqual(root.find("Ch1_data_header/Parameters/Offset").get("Val"), "0.5000")
        self.assertEqual([c.text for c in root.find("Data/Log")], ["2026/06/03", "13:00:00", "0", "1.2345", "25.101", "1000.5"])

    def test_empty_header_fields(self):
        root = self.xle(HEADER.replace("Marsh\n", "").replace("Site 1\n", "") + TABLE)
        self.assertEqual(root.findtext("Instrument_info_data_header/Project_ID"), "")
        self.assertEqual(root.findtext("Instrument_info_data_header/Location"), "")
        self.assertEqual(root.findtext("Ch1_data_header/Unit"), "m")

    def test_parameter_names(self):
        root = self.xle(HEADER.replace("Offset: 0.000000 m", "Altitude (m): 1.5 m\nWater Density: 1.0 kg/L") + TABLE)
        self.assertEqual([p.tag for p in root.find("Ch1_data_header/Parameters")], ["Altitude_m", "Water_Density"])

    def test_fractions_of_a_second(self):
        root = self.xle(HEADER + """Date,Time,LEVEL,TEMPERATURE,CONDUCTIVITY
    2026/06/03,13:00:00.0,1,2,3
    2026/06/03,13:00:00.5,1,2,3
    """)
        self.assertEqual([m.text for m in root.findall("Data/Log/ms")], ["0", "500"])
        self.assertEqual(root.findtext("Instrument_info_data_header/Sample_rate"), "50")


if __name__ == "__main__":
    unittest.main()
