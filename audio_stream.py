from src.plugins.audio import AudioPlugin
import asyncio
import time
import signal
import sys
import debugpy

# debugpy.listen(5678)
# print("attach")
# debugpy.wait_for_client()

async def main():
    audio_plugin = AudioPlugin()
    await audio_plugin.setup()
    await audio_plugin.start()
    
    
    stop_event = asyncio.Event()

    def handle_signal():
        print("\n收到退出信号...")
        stop_event.set()
        
    loop = asyncio.get_running_loop()
    if sys.platform != "win32":  # macOS / Linux
        for sig in (signal.SIGINT, signal.SIGTERM):
            loop.add_signal_handler(sig, handle_stop)
    else:
        # Windows 不支持 add_signal_handler，用异步 sleep + KeyboardInterrupt 捕获
        asyncio.create_task(_windows_wait(stop_event))
    await stop_event.wait()
        
    print("正在关闭 AudioPlugin...")
    if hasattr(audio_plugin, "shutdown"):
        await audio_plugin.shutdown()
    print("已退出。")  


async def _windows_wait(stop_event):
    try:
        while not stop_event.is_set():
            await asyncio.sleep(1)
    except KeyboardInterrupt:
        stop_event.set()
if __name__ == "__main__":

    asyncio.run(main())









