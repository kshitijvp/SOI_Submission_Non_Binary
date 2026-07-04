file1 = "binary.bin"      # Transmitted file
file2 = "recovered.bin"     # Received file

with open(file1, "rb") as f1, open(file2, "rb") as f2:
    data1 = f1.read()
    data2 = f2.read()

if len(data1) != len(data2):
    print("Warning: Files have different sizes!")

min_len = min(len(data1), len(data2))

total_bits = min_len * 8
bit_errors = 0
error_positions = []

for byte_index in range(min_len):

    tx = data1[byte_index]
    rx = data2[byte_index]

    xor = tx ^ rx

    if xor != 0:
        # Check every bit (MSB first)
        for bit in range(8):
            mask = 1 << (7 - bit)

            if xor & mask:
                bit_errors += 1

                global_bit = byte_index * 8 + bit

                tx_bit = (tx >> (7 - bit)) & 1
                rx_bit = (rx >> (7 - bit)) & 1

                error_positions.append(
                    (global_bit, byte_index, bit, tx_bit, rx_bit)
                )

print("=" * 60)
print("Total Bytes      :", min_len)
print("Total Bits       :", total_bits)
print("Bit Errors       :", bit_errors)

if total_bits > 0:
    print("BER              :", bit_errors / total_bits)

print("=" * 60)

if bit_errors == 0:
    print("Files are IDENTICAL.")
else:
    print("Error locations:\n")

    for err in error_positions:
        global_bit, byte_idx, bit_idx, tx_bit, rx_bit = err

        print(
            f"Global Bit {global_bit:8d} | "
            f"Byte {byte_idx:6d} | "
            f"Bit {bit_idx} | "
            f"TX={tx_bit} RX={rx_bit}"
        )