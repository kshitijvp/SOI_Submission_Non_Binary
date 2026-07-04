INPUT_FILE = "binary.bin"

OUTPUT_I = "I_channel.pwl"
OUTPUT_Q = "Q_channel.pwl"

V_HIGH = 1.0
V_LOW  = -1.0

TRISE = 1e-9
TFALL = 1e-9

SYMBOL_PERIOD = 2e-3      # 2 ms (2 bits per symbol)
TON = 1e-3                # High for half symbol


# --------------------------
# Read binary file
# --------------------------
with open(INPUT_FILE, "rb") as f:
    data = f.read()

# Convert bytes to bit list
bits = []

for byte in data:
    for i in range(8):
        bits.append((byte >> (7-i)) & 1)

# If odd number of bits, pad one zero
if len(bits) % 2 != 0:
    bits.append(0)

# Split into I and Q
I_bits = bits[0::2]
Q_bits = bits[1::2]


def generate_pwl(bitstream, filename):

    t = 0.0

    with open(filename, "w") as out:

        for bit in bitstream:

            if bit == 1:

                out.write(f"{t:.9e} {V_HIGH}\n")
                out.write(f"{t+TON-TRISE:.9e} {V_HIGH}\n")
                out.write(f"{t+TON:.9e} {V_LOW}\n")
                out.write(f"{t+SYMBOL_PERIOD:.9e} {V_LOW}\n")

            else:

                out.write(f"{t:.9e} {V_LOW}\n")
                out.write(f"{t+SYMBOL_PERIOD:.9e} {V_LOW}\n")

            t += SYMBOL_PERIOD


generate_pwl(I_bits, OUTPUT_I)
generate_pwl(Q_bits, OUTPUT_Q)

print("Generated:")
print("  I_channel.pwl")
print("  Q_channel.pwl")