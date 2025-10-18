
kind = "input"
key = (
        "default_input_device"
        if kind == "input"
        else "default_output_device"
    )

print("key:", key)
print("type:", type(key))