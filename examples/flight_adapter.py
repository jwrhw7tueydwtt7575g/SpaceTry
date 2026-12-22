"""Local TCP dry run with an independent reference controller."""

import socket
from concurrent.futures import ThreadPoolExecutor
from spaceforge_mvp.analysis.flight_software import serve_tcp, exchange, reference


def main():
    with socket.socket() as listener, ThreadPoolExecutor(1) as pool:
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        task = pool.submit(serve_tcp, listener, 20)
        with socket.create_connection(listener.getsockname(), timeout=2) as sock:
            obs = (0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.02, 0)
            for i in range(20):
                obs = exchange(sock, reference(i, obs))
        task.result()
        print("Time, quaternion, angular velocity and watchdog", obs)


if __name__ == "__main__":
    main()
