import bisect

INPUT_FILE = "Draft1.txt"
OUTPUT_FILE = "recovered.bin"

SYMBOL_PERIOD = 2e-3      # Must match transmitter
THRESHOLD = 0.0

times = []
ivalues = []
qvalues = []

# ----------------------------------------------------
# Read LTspice output
# Columns:
# Time    V(i-out)    V(q-out)
# ----------------------------------------------------
with open(INPUT_FILE, "r") as f:
    next(f)  # Skip header

    for line in f:
        cols = line.split()

        if len(cols) < 3:
            continue

        times.append(float(cols[0]))
        ivalues.append(float(cols[1]))
        qvalues.append(float(cols[2]))


# ----------------------------------------------------
# Estimate propagation delay
# (use first transition of I or Q)
# ----------------------------------------------------
ilogic = [1 if v > THRESHOLD else 0 for v in ivalues]
qlogic = [1 if v > THRESHOLD else 0 for v in qvalues]

delay = None

for logic in (ilogic, qlogic):

    for i in range(1, len(logic)):

        if logic[i] != logic[i-1]:

            transition_time = times[i]

            ideal = round(transition_time / SYMBOL_PERIOD) * SYMBOL_PERIOD

            delay = transition_time - ideal
            break

    if delay is not None:
        break

if delay is None:
    delay = 0.0

print(f"Estimated delay = {delay*1e6:.2f} us")


# ----------------------------------------------------
# Recover I bits and Q bits
# ----------------------------------------------------
simulation_time = times[-1]

num_symbols = int((simulation_time - delay) / SYMBOL_PERIOD)

I_bits = []
Q_bits = []

for n in range(num_symbols):

    sample_time = delay + n * SYMBOL_PERIOD + SYMBOL_PERIOD / 2

    idx = bisect.bisect_left(times, sample_time)

    if idx >= len(times):
        break

    I_bits.append(1 if ivalues[idx] > THRESHOLD else 0)
    Q_bits.append(1 if qvalues[idx] > THRESHOLD else 0)

print("Recovered I bits :", len(I_bits))
print("Recovered Q bits :", len(Q_bits))


# ----------------------------------------------------
# Interleave I and Q back to original serial stream
# Original:
# I0 Q0 I1 Q1 I2 Q2 ...
# ----------------------------------------------------
bits = []

for ib, qb in zip(I_bits, Q_bits):
    bits.append(ib)
    bits.append(qb)

print("Recovered serial bits :", len(bits))


# ----------------------------------------------------
# Pad to byte boundary
# ----------------------------------------------------
while len(bits) % 8 != 0:
    bits.append(0)


# ----------------------------------------------------
# Convert bits to bytes
# ----------------------------------------------------
with open(OUTPUT_FILE, "wb") as f:

    for i in range(0, len(bits), 8):

        byte = 0

        for b in bits[i:i+8]:
            byte = (byte << 1) | b

        f.write(bytes([byte]))

print("Recovered bytes :", len(bits) // 8)
print("Saved as :", OUTPUT_FILE)