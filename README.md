# Communication Domain Pipeline

This repository contains a full-stack hardware-software pipeline demonstrating mixed-domain simulation. The pipeline integrates **Verilog hardware compression** (LZRW1), **Python-based digital modulation**, and **LTspice analog channel simulation**.

## Pipeline Architecture
1. **Compression**: A Verilog testbench running in ModelSim compresses the raw input file using the LZRW1 algorithm.
2. **Modulation**: Python reads the compressed binary data and generates Piecewise Linear (PWL) waveforms representing an I/Q transmission scheme.
3. **Analog Channel**: LTspice takes the I/Q PWL streams and runs an analog transient simulation representing a physical transmission channel.
4. **Demodulation**: Python parses the raw LTspice output, detects voltage thresholds, and recovers the transmitted binary stream.
5. **Decompression**: The recovered binary stream is passed back to ModelSim to be decompressed, recovering the original input file.

## Prerequisites
This pipeline is designed to run automatically on Windows machines without any hardcoded configuration paths. It auto-detects the following tools:
* **Python 3.x**
* **LTspice** (LTspice XVII or 24+, installed in Program Files or AppData)
* **ModelSim** (Intel FPGA or Mentor/Siemens, typically in \C:\intelFPGA\...\)

## How to Run
Simply execute the master pipeline script:
\\\cmd
python master.py
\\\
python master.py --input (your_file_name.txt)

The text files should be in the same folder as the master.py file or the main submission directory.

The script will orchestrate all simulation steps and print a detailed Bit Error Rate (BER) report comparing the original input to the decompressed output.

## Directory Structure
* \LTspice/\: Contains the LTspice netlist, schematic, and the \inary.bin\ input file.
* \hardware_compressor-main/\: Contains the Verilog source code for LZRW1 compression and decompression.
* \master.py\: The master integration script that manages the toolchain flow.
