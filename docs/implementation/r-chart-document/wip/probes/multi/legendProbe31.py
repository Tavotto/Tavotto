from legendTools31 import trial,verify_source,pool
try: trial()
finally:
    verify_source();pool.shutdown_all(wait=True)
