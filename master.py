#!/usr/bin/env python3
"""
================================================================================
  MASTER INTEGRATION SCRIPT -- Communication Domain Pipeline
================================================================================
  Pipeline:  Input File
              -> LZRW1 Compress   (ModelSim / Verilog)
              -> Binary -> PWL    (Python modulator)
              -> Analog Channel   (LTSpice simulation)
              -> PWL -> Binary    (Python demodulator)
              -> LZRW1 Decompress (ModelSim / Verilog)
              -> Output File + BER Report
================================================================================
"""

import os
import sys
import glob
import time
import shutil
import bisect
import argparse
import subprocess
import configparser
from pathlib import Path


# +============================================================================+
# |  CONSTANTS                                                               |
# +============================================================================+

SCRIPT_DIR   = Path(__file__).resolve().parent
LTSPICE_DIR  = SCRIPT_DIR / "LTspice"
VERILOG_DIR  = SCRIPT_DIR / "hardware_compressor-main"
WORK_DIR     = SCRIPT_DIR / "pipeline_work"        # Scratch space for ModelSim

ASC_FILE     = LTSPICE_DIR / "Draft1.asc"
NET_FILE     = LTSPICE_DIR / "Draft1.net"

# Modulation parameters (must match python.py / recover.py)
V_HIGH       = 1.0
V_LOW        = -1.0
TRISE        = 1e-9
TFALL        = 1e-9
SYMBOL_PERIOD = 2e-3      # 2 ms per symbol (2 bits per symbol)
TON          = 1e-3        # High for half symbol
THRESHOLD    = 0.0


# +============================================================================+
# |  COLOURS & LOGGING                                                       |
# +============================================================================+

class C:
    """ANSI colour codes (Windows 10+ terminal supports these)."""
    HEADER  = "\033[95m"
    BLUE    = "\033[94m"
    CYAN    = "\033[96m"
    GREEN   = "\033[92m"
    YELLOW  = "\033[93m"
    RED     = "\033[91m"
    BOLD    = "\033[1m"
    DIM     = "\033[2m"
    RESET   = "\033[0m"


def banner(text: str):
    width = 72
    print()
    print(f"{C.BOLD}{C.CYAN}{'=' * width}{C.RESET}")
    print(f"{C.BOLD}{C.CYAN}  {text}{C.RESET}")
    print(f"{C.BOLD}{C.CYAN}{'=' * width}{C.RESET}")


def step_header(n: int, total: int, title: str):
    print()
    print(f"{C.BOLD}{C.BLUE}+- Step {n}/{total}: {title}{C.RESET}")
    print(f"{C.BLUE}|{C.RESET}")


def step_info(msg: str):
    print(f"{C.BLUE}|  {C.RESET}{msg}")


def step_ok(msg: str):
    print(f"{C.BLUE}|  {C.GREEN}* {msg}{C.RESET}")


def step_warn(msg: str):
    print(f"{C.BLUE}|  {C.YELLOW}! {msg}{C.RESET}")


def step_fail(msg: str):
    print(f"{C.BLUE}|  {C.RED}X {msg}{C.RESET}")


def step_done(elapsed: float):
    print(f"{C.BLUE}|{C.RESET}")
    print(f"{C.BOLD}{C.BLUE}+- Done ({elapsed:.1f}s){C.RESET}")


def fatal(msg: str):
    print(f"\n{C.RED}{C.BOLD}FATAL: {msg}{C.RESET}")
    sys.exit(1)


# +============================================================================+
# |  TOOL DISCOVERY                                                          |
# +============================================================================+

def find_ltspice(config_path: str | None = None) -> Path:
    """Locate the LTspice executable."""
    # 1) Check config.ini
    if config_path:
        p = Path(config_path)
        if p.is_file():
            return p

    # 2) Common installation paths
    candidates = [
        # LTspice 24+ (Analog Devices)
        Path(r"C:\Program Files\ADI\LTspice\LTspice.exe"),
        # LTspice XVII (Linear Technology)
        Path(r"C:\Program Files\LTC\LTspiceXVII\XVIIx64.exe"),
        Path(r"C:\Program Files (x86)\LTC\LTspiceIV\scad3.exe"),
    ]

    # Include local user AppData installations
    local_appdata = os.environ.get("LOCALAPPDATA")
    if local_appdata:
        candidates.extend([
            Path(local_appdata) / "Programs" / "ADI" / "LTspice" / "LTspice.exe",
            Path(local_appdata) / "Programs" / "LTC" / "LTspice" / "LTspice.exe",
            Path(local_appdata) / "LTspice" / "LTspice.exe",
        ])

    appdata = os.environ.get("APPDATA")
    if appdata:
        candidates.extend([
            Path(appdata) / "Programs" / "ADI" / "LTspice" / "LTspice.exe",
            Path(appdata) / "LTspice" / "LTspice.exe",
        ])

    # 3) Search PATH
    which = shutil.which("LTspice")
    if which:
        candidates.insert(0, Path(which))

    # 4) Glob common install dirs
    for pattern in [
        r"C:\Program Files\ADI\LTspice*\LTspice.exe",
        r"C:\Program Files\LTC\*\*.exe",
    ]:
        candidates.extend(Path(p) for p in glob.glob(pattern))

    for c in candidates:
        if c.is_file():
            return c

    fatal(
        "Could not find LTspice.\n"
        "  -> Set the path in config.ini:\n"
        "    [paths]\n"
        "    ltspice = C:\\path\\to\\LTspice.exe"
    )


def find_modelsim(config_path: str | None = None) -> Path:
    """Locate the ModelSim bin directory (containing vsim, vlog, vlib)."""
    # 1) Check config.ini
    if config_path:
        p = Path(config_path)
        if (p / "vsim.exe").is_file():
            return p

    # 2) Check PATH
    vsim = shutil.which("vsim")
    if vsim:
        return Path(vsim).parent

    # 3) Common installation paths
    candidates = []

    # Intel FPGA (Quartus bundled)
    for base in [r"C:\intelFPGA_lite", r"C:\intelFPGA", r"D:\intelFPGA_lite", r"D:\intelFPGA"]:
        for pattern in [f"{base}\\*\\modelsim_ase\\win32aloem",
                        f"{base}\\*\\modelsim_ase\\win64aloem",
                        f"{base}\\*\\questa_fse\\win64fse"]:
            candidates.extend(Path(p) for p in glob.glob(pattern))

    # Mentor/Siemens standalone
    for pattern in [
        r"C:\Mentor\ModelSim*\win*",
        r"C:\modeltech*\win*",
        r"D:\Modelsim\*\win*",
        r"D:\Modelsim",
    ]:
        candidates.extend(Path(p) for p in glob.glob(pattern))

    # Also check D:\Modelsim directly (common user setup)
    candidates.append(Path(r"D:\Modelsim"))

    for c in candidates:
        if c.is_dir() and ((c / "vsim.exe").is_file() or (c / "vlog.exe").is_file()):
            return c

    fatal(
        "Could not find ModelSim.\n"
        "  -> Set the path in config.ini:\n"
        "    [paths]\n"
        "    modelsim = C:\\path\\to\\modelsim\\win32aloem"
    )


def load_config() -> tuple[Path, Path]:
    """Load config.ini and discover tool paths."""
    cfg = configparser.ConfigParser()
    cfg_file = SCRIPT_DIR / "config.ini"
    if cfg_file.is_file():
        cfg.read(str(cfg_file))

    ltspice_cfg  = cfg.get("paths", "ltspice",  fallback=None)
    modelsim_cfg = cfg.get("paths", "modelsim", fallback=None)

    ltspice_exe  = find_ltspice(ltspice_cfg)
    modelsim_bin = find_modelsim(modelsim_cfg)

    return ltspice_exe, modelsim_bin


# +============================================================================+
# |  HELPER: Run a subprocess                                               |
# +============================================================================+

def run(cmd: list[str], cwd: Path, label: str, timeout: int = 600) -> str:
    """Run a command, stream output, and return combined stdout+stderr."""
    step_info(f"Running: {' '.join(str(c) for c in cmd)}")
    try:
        result = subprocess.run(
            cmd,
            cwd=str(cwd),
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        if result.stdout.strip():
            for line in result.stdout.strip().splitlines():
                step_info(f"  {C.DIM}{line}{C.RESET}")
        if result.returncode != 0:
            step_fail(f"{label} exited with code {result.returncode}")
            if result.stderr.strip():
                for line in result.stderr.strip().splitlines():
                    step_info(f"  {C.RED}{line}{C.RESET}")
            fatal(f"{label} failed.")
        return result.stdout
    except subprocess.TimeoutExpired:
        fatal(f"{label} timed out after {timeout}s.")
    except FileNotFoundError as e:
        fatal(f"Command not found: {e}")


def validate_file(path: Path, label: str):
    """Assert that a file exists and is non-empty."""
    if not path.is_file():
        step_fail(f"{label} not found: {path}")
        fatal(f"Expected output file missing: {path}")
    size = path.stat().st_size
    if size == 0:
        step_fail(f"{label} is empty (0 bytes): {path}")
        fatal(f"Output file is empty: {path}")
    step_ok(f"{label}: {path.name} ({size} bytes)")


# +============================================================================+
# |  STEP 1: COMPRESS (ModelSim)                                            |
# +============================================================================+

def generate_compress_testbench(input_file: Path, output_bin: Path, tb_dir: Path) -> Path:
    """
    Generate a modified testbench that reads `input_file` and writes
    `output_bin`.  Returns the path to the generated .v file.
    """
    # Normalise paths to forward slashes for Verilog $fopen
    in_path  = str(input_file).replace("\\", "/")
    out_path = str(output_bin).replace("\\", "/")

    tb = tb_dir / "tb_lzrw1_gen.v"
    tb.write_text(f"""`timescale 1ns / 1ps

module tb_lzrw1();

    reg clk;
    reg rst;
    reg start;
    reg [7:0] data_in;
    reg data_in_valid;
    reg eof;

    wire [7:0] out_literal;
    wire [11:0] out_match_offset;
    wire [3:0] out_match_len;
    wire out_is_match;
    wire out_valid;
    wire done;

    integer in_file_id, out_file_id, char_in;

    reg [15:0] control_word;
    reg [7:0]  item_buffer [0:47];
    integer    item_count;
    integer    byte_count;
    integer    i;

    lzrw1_compressor uut (
        .clk(clk),
        .rst(rst),
        .start(start),
        .data_in(data_in),
        .data_in_valid(data_in_valid),
        .eof(eof),
        .out_literal(out_literal),
        .out_match_offset(out_match_offset),
        .out_match_len(out_match_len),
        .out_is_match(out_is_match),
        .out_valid(out_valid),
        .done(done)
    );

    always #5 clk = ~clk;

    initial begin
        clk = 0; rst = 1; start = 0;
        data_in = 0; data_in_valid = 0; eof = 0;
        control_word = 0; item_count = 0; byte_count = 0;

        in_file_id = $fopen("{in_path}", "rb");
        out_file_id = $fopen("{out_path}", "wb");

        if (in_file_id == 0 || out_file_id == 0) begin
            $display("ERROR: File I/O failure.");
            $finish;
        end

        #20 rst = 0;
        #10 start = 1;
        #10 start = 0;

        $display("Starting compression...");

        while (!$feof(in_file_id)) begin
            char_in = $fgetc(in_file_id);
            if (char_in != -1) begin
                data_in = char_in[7:0];
                data_in_valid = 1;
                #10;
            end
        end

        data_in_valid = 0;
        eof = 1;
        #10 eof = 0;

        wait (done == 1'b1);

        if (item_count > 0) begin
            $fwrite(out_file_id, "%c%c", control_word[7:0], control_word[15:8]);
            for(i = 0; i < byte_count; i = i + 1) begin
                $fwrite(out_file_id, "%c", item_buffer[i]);
            end
        end

        #50;
        $fclose(in_file_id);
        $fclose(out_file_id);

        $display("Compression complete. Output: {out_path}");
        $finish;
    end

    always @(posedge clk) begin
        if (out_valid) begin
            if (out_is_match) begin
                control_word[item_count] = 1'b1;
                item_buffer[byte_count]   = {{out_match_len[3:0], out_match_offset[11:8]}};
                item_buffer[byte_count+1] = out_match_offset[7:0];
                byte_count = byte_count + 2;
            end else begin
                control_word[item_count] = 1'b0;
                item_buffer[byte_count] = out_literal;
                byte_count = byte_count + 1;
            end

            item_count = item_count + 1;

            if (item_count == 16) begin
                $fwrite(out_file_id, "%c%c", control_word[7:0], control_word[15:8]);
                for(i = 0; i < byte_count; i = i + 1) begin
                    $fwrite(out_file_id, "%c", item_buffer[i]);
                end

                item_count = 0;
                byte_count = 0;
                control_word = 0;
            end
        end
    end
endmodule
""", encoding="utf-8")
    return tb


def generate_decompress_testbench(input_bin: Path, output_file: Path, tb_dir: Path) -> Path:
    """
    Generate a modified decompressor testbench that reads `input_bin` and
    writes `output_file`.  Returns the path to the generated .v file.
    """
    in_path  = str(input_bin).replace("\\", "/")
    out_path = str(output_file).replace("\\", "/")

    tb = tb_dir / "tb_lzrw1_decompress_gen.v"
    tb.write_text(f"""`timescale 1ns / 1ps

module tb_lzrw1_decompressor();

    reg clk;
    reg rst;
    reg start;
    reg [7:0] data_in;
    reg data_in_valid;
    reg eof;

    wire [7:0] data_out;
    wire out_valid;
    wire done;

    integer in_file_id, out_file_id, char_in;

    lzrw1_decompressor uut (
        .clk(clk),
        .rst(rst),
        .start(start),
        .data_in(data_in),
        .data_in_valid(data_in_valid),
        .eof(eof),
        .data_out(data_out),
        .out_valid(out_valid),
        .done(done)
    );

    always #5 clk = ~clk;

    initial begin
        clk = 0; rst = 1; start = 0;
        data_in = 0; data_in_valid = 0; eof = 0;

        in_file_id = $fopen("{in_path}", "rb");
        out_file_id = $fopen("{out_path}", "wb");

        if (in_file_id == 0 || out_file_id == 0) begin
            $display("ERROR: File I/O failure. Ensure compressed file exists.");
            $finish;
        end

        #20 rst = 0;
        #10 start = 1;
        #10 start = 0;

        $display("Starting decompression...");

        while (!$feof(in_file_id)) begin
            char_in = $fgetc(in_file_id);
            if (char_in != -1) begin
                data_in = char_in[7:0];
                data_in_valid = 1;
                #10;
            end
        end

        data_in_valid = 0;
        eof = 1;
        #10 eof = 0;

        wait (done == 1'b1);

        #50;
        $fclose(in_file_id);
        $fclose(out_file_id);

        $display("Decompression complete. Output: {out_path}");
        $finish;
    end

    always @(posedge clk) begin
        if (out_valid) begin
            $fwrite(out_file_id, "%c", data_out);
        end
    end
endmodule
""", encoding="utf-8")
    return tb


def step_compress(input_file: Path, modelsim_bin: Path) -> Path:
    """Run LZRW1 compression via ModelSim. Returns path to compressed .bin."""
    t0 = time.time()
    step_header(1, 6, "LZRW1 Compression (ModelSim)")

    # Prepare working directory
    sim_dir = WORK_DIR / "compress"
    sim_dir.mkdir(parents=True, exist_ok=True)

    compressed_bin = sim_dir / "compressed_out.bin"
    if compressed_bin.exists():
        compressed_bin.unlink()

    # Copy Verilog sources
    for vfile in ["lzrw1_compressor.v"]:
        shutil.copy2(VERILOG_DIR / vfile, sim_dir / vfile)
    step_ok("Copied Verilog source files")

    # Generate testbench with correct paths
    tb_path = generate_compress_testbench(input_file, compressed_bin, sim_dir)
    step_ok(f"Generated testbench: {tb_path.name}")

    # ModelSim commands
    vlib = modelsim_bin / "vlib.exe"
    vlog = modelsim_bin / "vlog.exe"
    vsim = modelsim_bin / "vsim.exe"

    # If .exe variants don't exist, try without extension (Linux/WSL)
    if not vlib.is_file():
        vlib = modelsim_bin / "vlib"
    if not vlog.is_file():
        vlog = modelsim_bin / "vlog"
    if not vsim.is_file():
        vsim = modelsim_bin / "vsim"

    # Create work library
    work_lib = sim_dir / "work"
    if work_lib.exists():
        shutil.rmtree(work_lib)
    run([str(vlib), "work"], cwd=sim_dir, label="vlib")

    # Compile
    run(
        [str(vlog), "lzrw1_compressor.v", tb_path.name],
        cwd=sim_dir, label="vlog (compress)"
    )

    # Simulate
    run(
        [str(vsim), "-c", "-do", "run -all; quit -f", "tb_lzrw1"],
        cwd=sim_dir, label="vsim (compress)", timeout=1200,
    )

    validate_file(compressed_bin, "Compressed output")
    step_done(time.time() - t0)
    return compressed_bin


# +============================================================================+
# |  STEP 2: MODULATE (Binary -> PWL)                                        |
# +============================================================================+

def generate_pwl(bitstream: list[int], filepath: Path):
    """Write a PWL file for one channel (I or Q)."""
    t = 0.0
    with open(filepath, "w") as out:
        for bit in bitstream:
            if bit == 1:
                out.write(f"{t:.9e} {V_HIGH}\n")
                out.write(f"{t + TON - TRISE:.9e} {V_HIGH}\n")
                out.write(f"{t + TON:.9e} {V_LOW}\n")
                out.write(f"{t + SYMBOL_PERIOD:.9e} {V_LOW}\n")
            else:
                out.write(f"{t:.9e} {V_LOW}\n")
                out.write(f"{t + SYMBOL_PERIOD:.9e} {V_LOW}\n")
            t += SYMBOL_PERIOD


def step_modulate(binary_file: Path) -> tuple[Path, Path]:
    """Convert binary file to I/Q PWL files. Returns (I_pwl, Q_pwl)."""
    t0 = time.time()
    step_header(2, 6, "Binary -> PWL Modulation")

    # Read binary
    with open(binary_file, "rb") as f:
        data = f.read()
    step_info(f"Input: {binary_file.name} ({len(data)} bytes)")

    # Bytes -> bits
    bits = []
    for byte in data:
        for i in range(8):
            bits.append((byte >> (7 - i)) & 1)

    # Pad if odd
    if len(bits) % 2 != 0:
        bits.append(0)

    step_info(f"Total bits: {len(bits)}  (I: {len(bits)//2}, Q: {len(bits)//2})")

    # Split into I and Q
    I_bits = bits[0::2]
    Q_bits = bits[1::2]

    # Generate PWL files in the LTSpice directory
    i_pwl = LTSPICE_DIR / "I_channel.pwl"
    q_pwl = LTSPICE_DIR / "Q_channel.pwl"

    generate_pwl(I_bits, i_pwl)
    generate_pwl(Q_bits, q_pwl)

    validate_file(i_pwl, "I-channel PWL")
    validate_file(q_pwl, "Q-channel PWL")

    sim_time = len(I_bits) * SYMBOL_PERIOD
    step_info(f"Simulation time required: {sim_time*1e3:.1f} ms")

    step_done(time.time() - t0)
    return i_pwl, q_pwl


# +============================================================================+
# |  STEP 3: LTSpice CHANNEL SIMULATION                                     |
# +============================================================================+

def patch_netlist(num_i_bits: int) -> Path:
    """
    Read the existing Draft1.net netlist and produce a patched copy that:
      1. Sets .tran to the correct simulation duration
      2. Uses the correct PWL file paths (already relative in the .asc)
    Returns path to the patched netlist.
    """
    sim_time = num_i_bits * SYMBOL_PERIOD  # seconds

    patched = LTSPICE_DIR / "Draft1_run.net"
    lines = NET_FILE.read_text(encoding="utf-8", errors="replace").splitlines()

    out_lines = []
    tran_written = False
    for line in lines:
        # Replace .tran directives
        stripped = line.strip()
        if stripped.startswith(".tran") and not stripped.startswith("* "):
            if not tran_written:
                out_lines.append(f".tran {sim_time}")
                tran_written = True
            # Skip old .tran lines
        elif stripped.startswith("* .tran"):
            # Skip commented-out .tran lines
            out_lines.append(line)
        else:
            out_lines.append(line.replace("SHRIKANT", "Vinayak"))

    if not tran_written:
        # Insert before .backanno
        idx = next((i for i, l in enumerate(out_lines) if ".backanno" in l), len(out_lines))
        out_lines.insert(idx, f".tran {sim_time}")

    patched.write_text("\n".join(out_lines) + "\n", encoding="utf-8")
    return patched


def step_ltspice(ltspice_exe: Path, num_i_bits: int) -> Path:
    """Run the LTSpice simulation. Returns path to output .txt file."""
    t0 = time.time()
    step_header(3, 6, "LTSpice Analog Channel Simulation")

    # Patch netlist with correct simulation time
    patched_net = patch_netlist(num_i_bits)

    log_file = patched_net.with_suffix(".log")
    raw_file = patched_net.with_suffix(".raw")
    txt_file = patched_net.with_suffix(".txt")
    
    for old_file in [log_file, raw_file, txt_file]:
        if old_file.exists():
            try:
                old_file.unlink()
            except OSError:
                pass

    step_ok(f"Patched netlist: {patched_net.name}  (.tran {num_i_bits * SYMBOL_PERIOD})")

    # Run LTSpice in batch mode
    # LTSpice produces a .raw file, and if we add a .MEAS or export,
    # it can produce text.  However the existing workflow uses the .txt
    # export.  We run via the .asc so LTSpice resolves relative paths.
    #
    # LTSpice batch: LTspice.exe -b <netlist>
    step_info("Running LTSpice in batch mode (this may take a while)...")

    run(
        [str(ltspice_exe), "-b", str(patched_net)],
        cwd=LTSPICE_DIR,
        label="LTSpice",
        timeout=1800,   # LTSpice can be slow for long transients
    )

    # LTSpice writes a .raw file alongside the netlist
    raw_file = patched_net.with_suffix(".raw")
    if not raw_file.is_file():
        # Fall back: maybe it wrote to Draft1_run.raw
        raw_file = LTSPICE_DIR / "Draft1_run.raw"

    # Wait for the log file to indicate completion, as LTspice might return
    # before fully flushing the .raw file to disk.
    log_file = patched_net.with_suffix(".log")
    
    wait_time = 0
    while wait_time < 300:
        if log_file.is_file():
            try:
                log_content = log_file.read_text(encoding="utf-8", errors="replace")
                if "Total elapsed time:" in log_content:
                    time.sleep(2)
                    # Wait for LTSpice to release the .raw file lock.
                    # LTSpice pre-allocates the file size, so checking size isn't enough.
                    # It periodically updates the header (No. Points:) while running.
                    if raw_file.is_file():
                        locked = True
                        lock_wait = 0
                        temp_name = raw_file.with_suffix(".raw.tmp")
                        while locked and lock_wait < 30:
                            try:
                                raw_file.rename(temp_name)
                                temp_name.rename(raw_file)
                                locked = False
                            except PermissionError:
                                time.sleep(1)
                                lock_wait += 1
                    break
            except Exception:
                pass
        time.sleep(2)
        wait_time += 2

    if raw_file.is_file():
        step_ok(f"Raw output: {raw_file.name} ({raw_file.stat().st_size} bytes)")
    else:
        step_warn("No .raw file found  will attempt to use existing Draft1.txt")

    # Convert .raw -> .txt using LTSpice's built-in export
    # LTSpice doesn't have a direct CLI for ASCII export, but running -b
    # on a netlist with text output configured in the .asc will produce it.
    #
    # The existing Draft1.txt was generated manually from the GUI.
    # For automation, we check if a new output exists; otherwise use existing.
    output_txt = LTSPICE_DIR / "Draft1.txt"
    new_txt = LTSPICE_DIR / "Draft1_run.txt"

    # If LTSpice produced a log, check it
    log_file = patched_net.with_suffix(".log")
    if log_file.is_file():
        log_content = log_file.read_text(encoding="utf-8", errors="replace")
        step_info(f"LTSpice log ({log_file.name}):")
        for line in log_content.strip().splitlines()[-5:]:
            step_info(f"  {C.DIM}{line}{C.RESET}")

    # Try to export the raw file to text format using LTSpice
    if raw_file.is_file():
        # Attempt raw-to-text conversion
        # Note: Some LTSpice versions support -ascii flag at simulation time
        # If Draft1_run.txt was not auto-produced, we need to parse .raw
        if not new_txt.is_file():
            step_info("Attempting .raw to text export...")
            # LTSpice raw files can be binary or ASCII; try parsing directly
            txt_from_raw = convert_raw_to_txt(raw_file, new_txt)
            if txt_from_raw:
                output_txt = new_txt
            else:
                step_warn("Could not parse .raw file. Falling back to existing Draft1.txt")
        else:
            output_txt = new_txt

    validate_file(output_txt, "LTSpice output")
    step_done(time.time() - t0)
    return output_txt


def convert_raw_to_txt(raw_path: Path, txt_path: Path) -> bool:
    """
    Attempt to parse an LTSpice .raw file and extract V(i-out) and V(q-out)
    columns into a tab-separated text file compatible with recover.py.

    LTSpice .raw files can be binary (float64) or ASCII.
    Returns True on success, False on failure.
    """
    try:
        with open(raw_path, "rb") as f:
            header_bytes = f.read(65536)

        # Check if ASCII or binary
        is_utf16 = b"T\x00i\x00t\x00l\x00e\x00:\x00" in header_bytes[:256]
        encoding = "utf-16le" if is_utf16 else "utf-8"
        header_str = header_bytes.decode(encoding, errors="replace")

        if "Binary:" in header_str:
            return _parse_binary_raw(raw_path, txt_path)
        elif "Values:" in header_str:
            return _parse_ascii_raw(raw_path, txt_path)
        else:
            step_warn("Unrecognised .raw format")
            return False

    except Exception as e:
        step_warn(f"Raw parse error: {e}")
        return False


def _parse_binary_raw(raw_path: Path, txt_path: Path) -> bool:
    """Parse a binary LTSpice .raw file."""
    import struct

    with open(raw_path, "rb") as f:
        content = f.read()

    # Parse header
    is_utf16 = b"T\x00i\x00t\x00l\x00e\x00:\x00" in content[:256]
    if is_utf16:
        marker1 = "Binary:\n".encode("utf-16le")
        marker2 = "Binary:\r\n".encode("utf-16le")
        encoding = "utf-16le"
    else:
        marker1 = b"Binary:\n"
        marker2 = b"Binary:\r\n"
        encoding = "utf-8"

    header_end = content.find(marker1)
    if header_end == -1:
        header_end = content.find(marker2)
        data_start = header_end + len(marker2)
    else:
        data_start = header_end + len(marker1)

    if header_end == -1:
        return False

    header = content[:header_end].decode(encoding, errors="replace")

    # Extract number of variables and points
    num_vars = 0
    num_points = 0
    var_names = []
    in_variables = False

    for line in header.splitlines():
        if line.startswith("No. Variables:"):
            num_vars = int(line.split(":")[1].strip())
        elif line.startswith("No. Points:"):
            num_points = int(line.split(":")[1].strip())
        elif line.startswith("Variables:"):
            in_variables = True
        elif in_variables:
            parts = line.strip().split()
            if len(parts) >= 2:
                var_names.append(parts[1].lower())

    if num_vars == 0 or num_points == 0:
        return False

    # Find indices for time, V(i-out), V(q-out)
    time_idx = None
    i_out_idx = None
    q_out_idx = None

    for idx, name in enumerate(var_names):
        if name == "time":
            time_idx = idx
        elif name in ("v(i-out)", "v(i_out)"):
            i_out_idx = idx
        elif name in ("v(q-out)", "v(q_out)"):
            q_out_idx = idx

    if time_idx is None or i_out_idx is None or q_out_idx is None:
        step_warn(f"Could not find required variables. Found: {var_names}")
        return False

    # Parse binary data
    # Check flags for precision
    is_double = "double" in header.lower()
    
    if is_double:
        point_size = num_vars * 8
        fmt = f"<{num_vars}d"
    else:
        point_size = 8 + (num_vars - 1) * 4
        fmt = f"<d{num_vars - 1}f"

    data = content[data_start:]

    if len(data) < num_points * point_size:
        step_warn(f"Binary data too short: {len(data)} bytes, expected {num_points * point_size}")
        return False

    with open(txt_path, "w") as out:
        out.write("time\tV(i-out)\tV(q-out)\n")
        for p in range(num_points):
            offset = p * point_size
            values = struct.unpack_from(fmt, data, offset)
            t_val = values[time_idx]
            i_val = values[i_out_idx]
            q_val = values[q_out_idx]
            out.write(f"{t_val:.12e}\t{i_val:.12e}\t{q_val:.12e}\n")

    step_ok(f"Exported {num_points} data points to {txt_path.name}")
    return True


def _parse_ascii_raw(raw_path: Path, txt_path: Path) -> bool:
    """Parse an ASCII LTSpice .raw file."""
    with open(raw_path, "r", encoding="utf-8", errors="replace") as f:
        content = f.read()

    # Find "Values:" section
    values_idx = content.find("Values:")
    if values_idx == -1:
        return False

    header = content[:values_idx]
    data_section = content[values_idx + len("Values:"):]

    # Parse variable names from header
    var_names = []
    in_variables = False
    num_vars = 0

    for line in header.splitlines():
        if line.startswith("No. Variables:"):
            num_vars = int(line.split(":")[1].strip())
        elif line.startswith("Variables:"):
            in_variables = True
        elif in_variables:
            parts = line.strip().split()
            if len(parts) >= 2:
                var_names.append(parts[1].lower())

    # Find relevant indices
    time_idx = None
    i_out_idx = None
    q_out_idx = None

    for idx, name in enumerate(var_names):
        if name == "time":
            time_idx = idx
        elif name in ("v(i-out)", "v(i_out)"):
            i_out_idx = idx
        elif name in ("v(q-out)", "v(q_out)"):
            q_out_idx = idx

    if time_idx is None or i_out_idx is None or q_out_idx is None:
        step_warn(f"Required variables not found. Have: {var_names}")
        return False

    # Parse data points (ASCII raw format: index\tvar0\n\tvar1\n\tvar2\n...)
    lines = data_section.strip().splitlines()
    with open(txt_path, "w") as out:
        out.write("time\tV(i-out)\tV(q-out)\n")

        point_values = []
        count = 0
        for line in lines:
            stripped = line.strip()
            if not stripped:
                continue

            # Check if this is a point index line (starts with a number followed by values)
            parts = stripped.split()
            if len(parts) >= 2 and parts[0].isdigit():
                # New point  first value on same line
                if point_values and len(point_values) == num_vars:
                    t_val = point_values[time_idx]
                    i_val = point_values[i_out_idx]
                    q_val = point_values[q_out_idx]
                    out.write(f"{t_val:.12e}\t{i_val:.12e}\t{q_val:.12e}\n")
                    count += 1
                point_values = [float(parts[1])]
            else:
                # Continuation value
                try:
                    point_values.append(float(stripped))
                except ValueError:
                    pass

        # Don't forget the last point
        if point_values and len(point_values) == num_vars:
            t_val = point_values[time_idx]
            i_val = point_values[i_out_idx]
            q_val = point_values[q_out_idx]
            out.write(f"{t_val:.12e}\t{i_val:.12e}\t{q_val:.12e}\n")
            count += 1

    step_ok(f"Exported {count} data points to {txt_path.name}")
    return True


# +============================================================================+
# |  STEP 4: DEMODULATE (PWL -> Binary)                                      |
# +============================================================================+

def step_demodulate(ltspice_output: Path, output_bin: Path) -> Path:
    """
    Recover binary from LTSpice output.
    Adapted from recover.py  reads the 3-column tab-separated file.
    """
    t0 = time.time()
    step_header(4, 6, "PWL -> Binary Demodulation")

    times = []
    ivalues = []
    qvalues = []

    with open(ltspice_output, "r") as f:
        next(f)  # Skip header
        for line in f:
            cols = line.split()
            if len(cols) < 3:
                continue
            times.append(float(cols[0]))
            ivalues.append(float(cols[1]))
            qvalues.append(float(cols[2]))

    step_info(f"Read {len(times)} sample points from {ltspice_output.name}")

    # Estimate propagation delay
    ilogic = [1 if v > THRESHOLD else 0 for v in ivalues]
    qlogic = [1 if v > THRESHOLD else 0 for v in qvalues]

    delay = None
    for logic in (ilogic, qlogic):
        for i in range(1, len(logic)):
            if logic[i] != logic[i - 1]:
                transition_time = times[i]
                ideal = round(transition_time / SYMBOL_PERIOD) * SYMBOL_PERIOD
                delay = transition_time - ideal
                break
        if delay is not None:
            break

    if delay is None:
        delay = 0.0

    step_info(f"Estimated propagation delay: {delay * 1e6:.2f} us")

    # Recover I and Q bits
    simulation_time = times[-1]
    num_symbols = round((simulation_time - delay) / SYMBOL_PERIOD)

    I_bits = []
    Q_bits = []

    for n in range(num_symbols):
        sample_time = delay + n * SYMBOL_PERIOD + SYMBOL_PERIOD / 2
        idx = bisect.bisect_left(times, sample_time)
        if idx >= len(times):
            break
        I_bits.append(1 if ivalues[idx] > THRESHOLD else 0)
        Q_bits.append(1 if qvalues[idx] > THRESHOLD else 0)

    step_info(f"Recovered I bits: {len(I_bits)}")
    step_info(f"Recovered Q bits: {len(Q_bits)}")

    # Interleave
    bits = []
    for ib, qb in zip(I_bits, Q_bits):
        bits.append(ib)
        bits.append(qb)

    step_info(f"Recovered serial bits: {len(bits)}")

    # Pad to byte boundary
    while len(bits) % 8 != 0:
        bits.append(0)

    # Write output
    with open(output_bin, "wb") as f:
        for i in range(0, len(bits), 8):
            byte = 0
            for b in bits[i:i + 8]:
                byte = (byte << 1) | b
            f.write(bytes([byte]))

    validate_file(output_bin, "Recovered binary")
    step_done(time.time() - t0)
    return output_bin


# +============================================================================+
# |  STEP 5: DECOMPRESS (ModelSim)                                          |
# +============================================================================+

def step_decompress(compressed_bin: Path, modelsim_bin: Path) -> Path:
    """Run LZRW1 decompression via ModelSim. Returns path to output file."""
    t0 = time.time()
    step_header(5, 6, "LZRW1 Decompression (ModelSim)")

    sim_dir = WORK_DIR / "decompress"
    sim_dir.mkdir(parents=True, exist_ok=True)

    decompressed_file = sim_dir / "decompressed_out.bin"
    if decompressed_file.exists():
        decompressed_file.unlink()

    # Copy Verilog source
    shutil.copy2(VERILOG_DIR / "lzrw1_decompressor.v", sim_dir / "lzrw1_decompressor.v")
    step_ok("Copied Verilog source files")

    # Generate testbench
    tb_path = generate_decompress_testbench(compressed_bin, decompressed_file, sim_dir)
    step_ok(f"Generated testbench: {tb_path.name}")

    # ModelSim commands
    vlib = modelsim_bin / "vlib.exe"
    vlog = modelsim_bin / "vlog.exe"
    vsim = modelsim_bin / "vsim.exe"

    if not vlib.is_file():
        vlib = modelsim_bin / "vlib"
    if not vlog.is_file():
        vlog = modelsim_bin / "vlog"
    if not vsim.is_file():
        vsim = modelsim_bin / "vsim"

    work_lib = sim_dir / "work"
    if work_lib.exists():
        shutil.rmtree(work_lib)
    run([str(vlib), "work"], cwd=sim_dir, label="vlib")

    run(
        [str(vlog), "lzrw1_decompressor.v", tb_path.name],
        cwd=sim_dir, label="vlog (decompress)"
    )

    run(
        [str(vsim), "-c", "-do", "run -all; quit -f", "tb_lzrw1_decompressor"],
        cwd=sim_dir, label="vsim (decompress)", timeout=1200,
    )

    validate_file(decompressed_file, "Decompressed output")
    step_done(time.time() - t0)
    return decompressed_file


# +============================================================================+
# |  STEP 6: BER COMPARISON                                                 |
# +============================================================================+

def compute_ber(file1: Path, file2: Path, label: str):
    """Compare two binary files and report BER statistics."""
    with open(file1, "rb") as f:
        data1 = f.read()
    with open(file2, "rb") as f:
        data2 = f.read()

    if len(data1) != len(data2):
        step_warn(f"Size mismatch: {file1.name}={len(data1)}B  vs  {file2.name}={len(data2)}B")

    min_len = min(len(data1), len(data2))
    total_bits = min_len * 8
    bit_errors = 0
    error_positions = []

    for byte_idx in range(min_len):
        tx = data1[byte_idx]
        rx = data2[byte_idx]
        xor = tx ^ rx
        if xor != 0:
            for bit in range(8):
                mask = 1 << (7 - bit)
                if xor & mask:
                    bit_errors += 1
                    global_bit = byte_idx * 8 + bit
                    tx_bit = (tx >> (7 - bit)) & 1
                    rx_bit = (rx >> (7 - bit)) & 1
                    error_positions.append((global_bit, byte_idx, bit, tx_bit, rx_bit))

    # Print report
    print(f"{C.BLUE}|{C.RESET}")
    print(f"{C.BLUE}|  {C.BOLD}{label}{C.RESET}")
    print(f"{C.BLUE}|  {'-' * 50}{C.RESET}")
    print(f"{C.BLUE}|  {C.RESET}Total Bytes      : {min_len}")
    print(f"{C.BLUE}|  {C.RESET}Total Bits       : {total_bits}")
    print(f"{C.BLUE}|  {C.RESET}Bit Errors       : {bit_errors}")
    if total_bits > 0:
        ber = bit_errors / total_bits
        print(f"{C.BLUE}|  {C.RESET}BER              : {ber:.6e}")

    if bit_errors == 0:
        print(f"{C.BLUE}|  {C.GREEN}{C.BOLD}* Files are IDENTICAL *{C.RESET}")
    else:
        print(f"{C.BLUE}|  {C.YELLOW}Error locations (first 20):{C.RESET}")
        for err in error_positions[:20]:
            global_bit, byte_idx, bit_idx, tx_bit, rx_bit = err
            print(
                f"{C.BLUE}|    {C.RESET}"
                f"Bit {global_bit:8d} | Byte {byte_idx:6d} | "
                f"Bit {bit_idx} | TX={tx_bit} RX={rx_bit}"
            )
        if len(error_positions) > 20:
            print(f"{C.BLUE}|    {C.DIM}... and {len(error_positions) - 20} more{C.RESET}")

    return bit_errors, total_bits


def step_compare(original: Path, compressed: Path, recovered: Path, decompressed: Path) -> bool:
    """Run BER comparison for both stages. Returns True if full pipeline is identical."""
    t0 = time.time()
    step_header(6, 6, "BER Comparison & Verification")

    # Comparison 1: Compressed vs Recovered (post-channel, pre-decompress)
    compute_ber(compressed, recovered, "Channel BER (Compressed vs Recovered after channel)")

    print(f"{C.BLUE}|{C.RESET}")

    # Comparison 2: Original vs Decompressed (full pipeline)
    pipeline_errors, _ = compute_ber(original, decompressed, "Full Pipeline (Original vs Decompressed)")

    step_done(time.time() - t0)
    return pipeline_errors == 0


# +============================================================================+
# |  MAIN                                                                    |
# +============================================================================+

def main():
    # Enable ANSI colours on Windows
    os.system("")

    parser = argparse.ArgumentParser(
        description="Master pipeline: Compress -> Modulate -> Channel -> Demodulate -> Decompress",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "--input", "-i",
        type=str,
        default=str(LTSPICE_DIR / "binary.bin"),
        help="Input binary file to transmit (default: LTspice/binary.bin)",
    )
    parser.add_argument(
        "--skip-compress", action="store_true",
        help="Skip compression step (use input file directly for modulation)",
    )
    parser.add_argument(
        "--skip-decompress", action="store_true",
        help="Skip decompression step",
    )
    parser.add_argument(
        "--skip-ltspice", action="store_true",
        help="Skip LTSpice simulation (use existing Draft1.txt)",
    )
    args = parser.parse_args()

    input_file = Path(args.input).resolve()
    if not input_file.is_file():
        fatal(f"Input file not found: {input_file}")

    # -- Banner ----------------------------------------------------------
    banner("Communication Domain Pipeline  Master Script")
    print(f"  Input file : {input_file}")
    print(f"  Input size : {input_file.stat().st_size} bytes")
    print(f"  LTSpice dir: {LTSPICE_DIR}")
    print(f"  Verilog dir: {VERILOG_DIR}")
    print(f"  Work dir   : {WORK_DIR}")

    # -- Discover tools --------------------------------------------------
    total_t0 = time.time()

    ltspice_exe, modelsim_bin = load_config()
    print(f"\n  {C.GREEN}LTSpice  : {ltspice_exe}{C.RESET}")
    print(f"  {C.GREEN}ModelSim : {modelsim_bin}{C.RESET}")

    # -- Prepare work directory ------------------------------------------
    WORK_DIR.mkdir(parents=True, exist_ok=True)

    # -- STEP 1: Compress ------------------------------------------------
    if args.skip_compress:
        step_header(1, 6, "LZRW1 Compression  SKIPPED")
        step_warn("Using input file directly (no compression)")
        compressed = input_file
        modulate_input = input_file
        step_done(0)
    else:
        compressed = step_compress(input_file, modelsim_bin)
        modulate_input = compressed

    # -- STEP 2: Modulate ------------------------------------------------
    i_pwl, q_pwl = step_modulate(modulate_input)

    # Count I bits for simulation time calculation
    with open(modulate_input, "rb") as f:
        mod_data = f.read()
    total_bits_mod = len(mod_data) * 8
    if total_bits_mod % 2 != 0:
        total_bits_mod += 1
    num_i_bits = total_bits_mod // 2

    # -- STEP 3: LTSpice Channel ----------------------------------------
    if args.skip_ltspice:
        step_header(3, 6, "LTSpice Simulation  SKIPPED")
        ltspice_output = LTSPICE_DIR / "Draft1.txt"
        step_warn(f"Using existing output: {ltspice_output.name}")
        step_done(0)
    else:
        ltspice_output = step_ltspice(ltspice_exe, num_i_bits)

    # -- STEP 4: Demodulate ----------------------------------------------
    recovered_bin = WORK_DIR / "recovered.bin"
    step_demodulate(ltspice_output, recovered_bin)

    # -- STEP 5: Decompress ----------------------------------------------
    if args.skip_decompress:
        step_header(5, 6, "LZRW1 Decompression  SKIPPED")
        decompressed = recovered_bin
        step_warn("Skipping decompression")
        step_done(0)
    else:
        decompressed = step_decompress(recovered_bin, modelsim_bin)

    # -- STEP 6: BER Comparison ------------------------------------------
    is_identical = step_compare(input_file, compressed, recovered_bin, decompressed)

    # -- Summary ---------------------------------------------------------
    elapsed = time.time() - total_t0
    banner(f"Pipeline Complete  Total time: {elapsed:.1f}s")
    
    if is_identical:
        print(f"  {C.GREEN}{C.BOLD}SUCCESS: Input file matches final decompressed output perfectly!{C.RESET}")
    else:
        print(f"  {C.RED}{C.BOLD}FAILED: Input file does NOT match final decompressed output!{C.RESET}")
        
    print()

    print(f"  Outputs:")
    if not args.skip_compress:
        print(f"    Compressed   : {compressed}")
    print(f"    I-channel PWL: {i_pwl}")
    print(f"    Q-channel PWL: {q_pwl}")
    print(f"    LTSpice out  : {ltspice_output}")
    print(f"    Recovered    : {recovered_bin}")
    if not args.skip_decompress:
        print(f"    Decompressed : {decompressed}")
    print()


if __name__ == "__main__":
    main()
