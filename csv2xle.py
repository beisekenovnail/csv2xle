"""
csv2xle - turn Solinst Levelogger CSV exports back into .xle files.

The Levelogger software (Data Wizard, barometric compensation) opens .xle files, not .csv.
When only the CSV export is left, this program rebuilds the .xle from it.

    Window:        double-click csv2xle.exe   (or: python csv2xle.py)
    Command line:  python csv2xle.py logger.csv baro.csv -o output_folder
"""
import argparse
import csv
import glob
import os
import re
import statistics
import subprocess
import sys
from datetime import datetime
from xml.sax.saxutils import escape, quoteattr

# Logger type and model are not in the CSV. Defaults:
#   LTC   - copied from a real Levelogger 5 LTC .xle (Levelogger software 4.6.2)
#   Baro  - Barologger 5 (1.5 m range), best guess
#   other - Levelogger 5 (level + temperature)
LOGGERS = {
    "LTC (level, temperature, conductivity)": ("L5_LTC", "M5/C80"),
    "Barologger": ("L5_LT", "M1.5"),
    "Levelogger (level, temperature)": ("L5_LT", "M5"),
}


# ---------------------------------------------------------------- reading the CSV
def read_text(path):
    """CSV exports are often in Windows encoding (° and µ), so try UTF-8 first, then Windows-1252."""
    with open(path, "rb") as f:
        raw = f.read()
    for enc in ("utf-8-sig", "cp1252"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            pass
    return raw.decode("latin-1")


def read_solinst_csv(path, day_first=False):
    """Returns the header info, the channels (name, unit, parameters) and the data rows."""
    lines = read_text(path).splitlines()

    # the data table starts at the line "Date,Time,ms,LEVEL,..."
    start = next((i for i, l in enumerate(lines) if l.replace(" ", "").lower().startswith(("date,time", "date;time"))), None)
    if start is None:
        raise ValueError("no 'Date,Time,...' line found - is this a Solinst CSV export?")
    sep = ";" if ";" in lines[start] else ","   # Excel in many countries saves with ";" and decimal commas
    cols = [c.strip() for c in next(csv.reader([lines[start]], delimiter=sep))]
    has_ms = len(cols) > 2 and cols[2].lower() == "ms"
    names = [c for c in cols[3 if has_ms else 2:] if c]

    # header: "Serial_number:" / "Project ID:" / "Location:" with the value on the next line,
    # then one block per channel: "LEVEL" / "UNIT: m" / "Offset: 0.000000 m"
    # (Excel adds separators to the end of these lines when it saves the file again)
    head = [l.strip().rstrip(sep).strip() for l in lines[:start]]
    info = {}
    for i in range(len(head) - 1):
        if head[i].endswith(":"):
            value = head[i + 1]   # an empty field may be followed directly by the next one
            info[head[i][:-1].strip().lower()] = "" if value.endswith(":") or value in names else value
    channels = []
    for name in names:
        ch = {"name": name, "unit": "", "params": []}
        if name in head:
            k = head.index(name) + 1
            while k < len(head) and ":" in head[k] and head[k] not in names:
                key, value = [s.strip() for s in head[k].split(":", 1)]
                if key.upper() == "UNIT":
                    ch["unit"] = value
                else:   # e.g. "Offset: 0.000000 m"
                    number, _, unit = value.partition(" ")
                    if sep == ";":
                        number = number.replace(",", ".")
                    ch["params"].append((key, number, unit.strip()))
                k += 1
        channels.append(ch)

    # data rows
    rows = []
    for r in csv.reader(lines[start + 1:], delimiter=sep):
        r = [c.strip() for c in r]
        if len(r) < 3 or not r[0]:
            continue
        rows.append(r)
    if not rows:
        raise ValueError("the CSV has no data rows")
    times = parse_times([r[0] for r in rows], [r[1] for r in rows], day_first)
    first = 3 if has_ms else 2
    data = [r[first:first + len(names)] for r in rows]
    if sep == ";":
        data = [[v.replace(",", ".") for v in r] for r in data]
    ms = [r[2] if has_ms else str(t.microsecond // 1000) for r, t in zip(rows, times)]
    return dict(info=info, channels=channels, times=times, ms=ms, data=data)


def parse_times(dates, times, day_first=False):
    """Dates like 6/3/2026 (US), 03/06/2026 (day first) or 2026/06/03; times like 13:00:00 or 1:00:00 PM.
    Day first is used when a day is over 12 or when day_first is set."""
    parts = [d.replace("-", "/").replace(".", "/").split("/") for d in dates]
    if len(parts[0][0]) == 4:
        order = "%Y/%m/%d"
    elif day_first or any(int(p[0]) > 12 for p in parts):
        order = "%d/%m/%Y"
    else:
        order = "%m/%d/%Y"
    out = []
    for p, t in zip(parts, times):
        day = datetime.strptime("/".join(p), order)
        for f in ("%H:%M:%S", "%I:%M:%S %p", "%H:%M", "%I:%M %p", "%H:%M:%S.%f"):
            try:
                tm = datetime.strptime(t, f)
                break
            except ValueError:
                continue
        else:
            raise ValueError(f"cannot read the time '{t}'")
        out.append(day.replace(hour=tm.hour, minute=tm.minute, second=tm.second, microsecond=tm.microsecond))
    return out


def guess_logger(channels):
    """Logger type and model from the channels (they are not in the CSV)."""
    names = [c["name"].upper() for c in channels]
    if len(names) >= 3 or any(n.startswith("CON") for n in names):   # some loggers store "CON_UCTIVITY"
        return LOGGERS["LTC (level, temperature, conductivity)"]
    if channels and channels[0]["unit"].lower() in ("kpa", "psi", "mbar"):
        return LOGGERS["Barologger"]
    return LOGGERS["Levelogger (level, temperature)"]


# ---------------------------------------------------------------- writing the XLE
def tag(name):
    """A channel parameter as an XML tag: "Offset" stays, "Altitude (m)" becomes "Altitude_m"."""
    name = re.sub(r"[^\w.-]+", "_", name).strip("_") or "Parameter"
    return name if name[0].isalpha() else "_" + name


def xle_lines(d, instrument_type, model):
    """The .xle file, line by line, in the layout of Levelogger software 4.6.2."""
    info, chans, times = d["info"], d["channels"], d["times"]
    steps = [(b - a).total_seconds() for a, b in zip(times, times[1:])]
    sample_rate = int(round(statistics.median(steps) * 100)) if steps else 0   # in 1/100 s: 1 hour = 360000
    now = datetime.now()
    x = lambda s: escape(str(s))

    L = ['<?xml version="1.0" ?>',
         '<Body_xle>',
         '    <File_info>',
         '        <Company></Company>',
         '        <LICENCE></LICENCE>',
         f'        <Date>{now:%Y/%m/%d}</Date>',
         f'        <Time>{now:%H:%M:%S}</Time>',
         '        <FileName></FileName>',
         '        <Created_by>Version 4.6.2</Created_by>',
         '        <Downloaded_by>csv2xle</Downloaded_by>',
         '    </File_info>',
         '    <Instrument_info>',
         f'        <Instrument_type>{x(instrument_type)}</Instrument_type>',
         f'        <Model_number>{x(model)}</Model_number>',
         '        <Instrument_state>Stopped</Instrument_state>',
         f'        <Serial_number>{x(info.get("serial_number", ""))}</Serial_number>',
         '        <Battery_voltage>0.00000</Battery_voltage>',
         '        <Battery_charge>0.00</Battery_charge>',
         f'        <Channel>{len(chans)}</Channel>',
         '        <Firmware>1.005</Firmware>',
         '    </Instrument_info>',
         '    <Instrument_info_data_header>',
         f'        <Project_ID>{x(info.get("project id", ""))}</Project_ID>',
         f'        <Location>{x(info.get("location", ""))}</Location>',
         '        <Latitude>0.000</Latitude>',
         '        <Longtitude>0.000</Longtitude>',   # spelled like this in Solinst files
         f'        <Sample_rate>{sample_rate}</Sample_rate>',
         '        <Sample_mode>0</Sample_mode>',
         '        <!--Linear-->',
         '        <Memory_mode>Slate</Memory_mode>',
         '        <Event_ch>1</Event_ch>',
         '        <Event_threshold>0.000000</Event_threshold>',
         '        <Schedule />',
         f'        <Start_time>{times[0]:%Y/%m/%d %H:%M:%S}</Start_time>',
         f'        <Stop_time>{times[-1]:%Y/%m/%d %H:%M:%S}</Stop_time>',
         f'        <Num_log>{len(times)}</Num_log>',
         '    </Instrument_info_data_header>']

    for n, ch in enumerate(chans, 1):
        L += [f'    <Ch{n}_data_header>',
              f'        <Identification>{x(ch["name"])}</Identification>',
              f'        <Unit>{x(ch["unit"])}</Unit>']
        if ch["params"]:
            L.append('        <Parameters>')
            for key, number, unit in ch["params"]:
                try:
                    number = f"{float(number):.4f}"
                except ValueError:
                    pass
                L.append(f'            <{tag(key)} Val={quoteattr(number)} Unit={quoteattr(unit)} />')
            L.append('        </Parameters>')
        else:
            L.append('        <Parameters />')
        L.append(f'    </Ch{n}_data_header>')

    L.append('    <Data>')
    for i, (t, ms, values) in enumerate(zip(times, d["ms"], d["data"]), 1):
        L += [f'        <Log id="{i}">',
              f'            <Date>{t:%Y/%m/%d}</Date>',
              f'            <Time>{t:%H:%M:%S}</Time>',
              f'            <ms>{x(ms)}</ms>']
        L += [f'            <ch{k}>{x(v)}</ch{k}>' for k, v in enumerate(values, 1)]
        L.append('        </Log>')
    L += ['    </Data>', '</Body_xle>']
    return L


def convert(csv_path, out_dir=None, instrument_type="", model="", overwrite=False, day_first=False):
    """Converts one CSV. Returns (path of the .xle, short summary)."""
    d = read_solinst_csv(csv_path, day_first)
    auto_type, auto_model = guess_logger(d["channels"])
    instrument_type = instrument_type if instrument_type and instrument_type != "auto" else auto_type
    model = model if model and model != "auto" else auto_model
    out_dir = out_dir or os.path.dirname(os.path.abspath(csv_path))
    os.makedirs(out_dir, exist_ok=True)
    out = os.path.join(out_dir, os.path.splitext(os.path.basename(csv_path))[0] + ".xle")
    if os.path.exists(out) and not overwrite:
        raise FileExistsError(out)
    with open(out, "w", encoding="utf-8", newline="\r\n") as f:   # Windows line ends, like Solinst files
        f.write("\n".join(xle_lines(d, instrument_type, model)) + "\n")
    t = d["times"]
    summary = (f'{len(t)} records, {t[0]:%Y-%m-%d %H:%M} - {t[-1]:%Y-%m-%d %H:%M}, '
               f'channels {", ".join(c["name"] for c in d["channels"])}, {instrument_type} {model}')
    return out, summary


# ---------------------------------------------------------------- window
def open_folder(path):
    if sys.platform.startswith("win"):
        os.startfile(path)
    elif sys.platform == "darwin":
        subprocess.run(["open", path])
    else:
        subprocess.run(["xdg-open", path])


def gui():
    import tkinter as tk
    from tkinter import ttk, filedialog, messagebox

    root = tk.Tk()
    root.title("CSV to XLE (Solinst)")
    root.geometry("660x500")
    root.minsize(560, 420)
    files = []
    out_var = tk.StringVar()
    type_var = tk.StringVar(value="auto")
    model_var = tk.StringVar(value="auto")
    day_first_var = tk.BooleanVar(value=False)

    f = ttk.Frame(root, padding=14)
    f.pack(fill="both", expand=True)
    f.columnconfigure(1, weight=1)

    def choose_files():
        chosen = filedialog.askopenfilenames(title="Choose CSV files", filetypes=[("CSV files", "*.csv"), ("All files", "*.*")])
        if not chosen:
            return
        files[:] = list(chosen)
        lst.delete(0, "end")
        for p in files:
            lst.insert("end", os.path.basename(p))
        out_var.set(os.path.join(os.path.dirname(files[0]), "xle"))

    def choose_folder():
        d = filedialog.askdirectory(title="Save the XLE files to")
        if d:
            out_var.set(d)

    def log(text):
        txt.configure(state="normal")
        txt.insert("end", text + "\n")
        txt.see("end")
        txt.configure(state="disabled")
        root.update_idletasks()

    def run():
        if not files:
            messagebox.showinfo("CSV to XLE", "Choose the CSV files first.")
            return
        out_dir = out_var.get().strip() or None
        done = 0
        for p in files:
            name = os.path.basename(p)
            try:
                try:
                    out, summary = convert(p, out_dir, type_var.get().strip(), model_var.get().strip(), day_first=day_first_var.get())
                except FileExistsError as e:
                    if not messagebox.askyesno("File exists", f"{os.path.basename(str(e))} already exists in\n{os.path.dirname(str(e))}\n\nReplace it?"):
                        log(f"skipped  {name} (file exists)")
                        continue
                    out, summary = convert(p, out_dir, type_var.get().strip(), model_var.get().strip(), overwrite=True, day_first=day_first_var.get())
                log(f"OK  {name}  ->  {os.path.basename(out)}\n    {summary}")
                done += 1
            except Exception as e:
                log(f"ERROR  {name}: {e}")
        log(f"Done: {done} of {len(files)} files saved to {out_dir or 'the CSV folder'}\n")
        if done:
            open_btn.state(["!disabled"])

    ttk.Label(f, text="1.  CSV files exported from the Levelogger software").grid(row=0, column=0, columnspan=2, sticky="w")
    ttk.Button(f, text="Choose CSV files...", command=choose_files).grid(row=0, column=2, sticky="e")
    lst = tk.Listbox(f, height=6)
    lst.grid(row=1, column=0, columnspan=3, sticky="nsew", pady=(6, 12))

    ttk.Label(f, text="2.  Save to").grid(row=2, column=0, sticky="w")
    ttk.Entry(f, textvariable=out_var).grid(row=2, column=1, sticky="ew", padx=8)
    ttk.Button(f, text="Browse...", command=choose_folder).grid(row=2, column=2, sticky="e")

    opt = ttk.Frame(f)
    opt.grid(row=3, column=0, columnspan=3, sticky="w", pady=(10, 0))
    ttk.Label(opt, text="Logger type").pack(side="left")
    ttk.Entry(opt, textvariable=type_var, width=10).pack(side="left", padx=(6, 14))
    ttk.Label(opt, text="Model").pack(side="left")
    ttk.Entry(opt, textvariable=model_var, width=10).pack(side="left", padx=6)
    ttk.Label(opt, text="(not in the CSV; auto = from the channels)", foreground="gray").pack(side="left", padx=6)

    ttk.Checkbutton(f, text="Day first: read 03/06/2026 as 3 June (found automatically when a day is over 12)",
                    variable=day_first_var).grid(row=4, column=0, columnspan=3, sticky="w", pady=(10, 0))

    btns = ttk.Frame(f)
    btns.grid(row=5, column=0, columnspan=3, sticky="w", pady=12)
    ttk.Button(btns, text="3.  Convert", command=run).pack(side="left")
    open_btn = ttk.Button(btns, text="Open folder", command=lambda: open_folder(out_var.get() or os.path.dirname(files[0])))
    open_btn.pack(side="left", padx=8)
    open_btn.state(["disabled"])

    txt = tk.Text(f, height=10, state="disabled", wrap="word")
    txt.grid(row=6, column=0, columnspan=3, sticky="nsew")
    f.rowconfigure(1, weight=1)
    f.rowconfigure(6, weight=2)
    root.mainloop()


# ---------------------------------------------------------------- command line
def expand(paths):
    """Windows does not expand *.csv for programs, so do it here."""
    out = []
    for p in paths:
        found = [] if os.path.exists(p) or not any(c in p for c in "*?") else sorted(glob.glob(p.replace("[", "[[]")))
        out += found or [p]
    return out


def cli(argv):
    ap = argparse.ArgumentParser(description="Convert Solinst Levelogger CSV exports to .xle files.")
    ap.add_argument("csv", nargs="+", help="CSV files")
    ap.add_argument("-o", "--out", help="output folder (default: the folder of each CSV)")
    ap.add_argument("-f", "--force", action="store_true", help="replace existing .xle files")
    ap.add_argument("--type", default="auto", help="logger type, e.g. L5_LTC (default: from the channels)")
    ap.add_argument("--model", default="auto", help="logger model, e.g. M5/C80 (default: from the channels)")
    ap.add_argument("--day-first", action="store_true", help="read 03/06/2026 as 3 June (default: 6 March, unless a day is over 12)")
    a = ap.parse_args(argv)
    failed = 0
    for p in expand(a.csv):
        try:
            out, summary = convert(p, a.out, a.type, a.model, a.force, a.day_first)
            print(f"{p} -> {out}\n    {summary}")
        except FileExistsError as e:
            print(f"{p}: {e} already exists (use -f to replace)", file=sys.stderr)
            failed += 1
        except Exception as e:
            print(f"{p}: ERROR {e}", file=sys.stderr)
            failed += 1
    return 1 if failed else 0


if __name__ == "__main__":
    if len(sys.argv) > 1:
        sys.exit(cli(sys.argv[1:]))
    else:
        gui()
