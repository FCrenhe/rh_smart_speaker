import psutil
from funasr import AutoModel
from typing import Optional, Tuple, List
import opuslib_next
import time
from funasr.utils.postprocess_utils import rich_transcription_postprocess
import soxr
from collections import deque

import sounddevice as sd
import numpy as np

import debugpy
debugpy.listen(5678)
print("attach")
debugpy.wait_for_client()


class AudioConfig:
    """
    音频配置类.
    """

    # 固定配置
    INPUT_SAMPLE_RATE = 16000  # 输入采样率16kHz
    # 输出采样率：官方服务器使用24kHz，其他使用16kHz
    #_ota_url = config.get_config("SYSTEM_OPTIONS.NETWORK.OTA_VERSION_URL")
    OUTPUT_SAMPLE_RATE = 24000 
    CHANNELS = 1

    # 动态获取帧长度
    FRAME_DURATION = 60

    # 根据不同采样率计算帧大小
    INPUT_FRAME_SIZE = int(INPUT_SAMPLE_RATE * (FRAME_DURATION / 1000))
    # Linux系统使用固定帧大小以减少PCM打印，其他系统动态计算
    OUTPUT_FRAME_SIZE = int(OUTPUT_SAMPLE_RATE * (FRAME_DURATION / 1000))



#print("attach")

# TAG = __name__
# print("TAG:", TAG)
# min_mem_bytes = 2 * 1024 * 1024 * 1024

# total_mem = psutil.virtual_memory().total

# print("total_mem:", total_mem)
# if total_mem < min_mem_bytes:
#     print(f"可用内存不足2G, 当前仅有 {total_mem / (1024*1024):.2f} MB，可能无法启动FunASR")


# model_dir = "models/SenseVoiceSmall"


# model = AutoModel(
#     model=model_dir,
#     vad_kwargs={"max_single_segment_time": 30000},
#     disable_update=True,
#     hub="hf",
#     # device="cuda:0",  # 启用GPU加速
# )

MAX_RETRIES = 2



def decode_opus(opus_data: List[bytes]) -> List[bytes]:
        """将Opus音频数据解码为PCM数据"""
        try:
            decoder = opuslib_next.Decoder(16000, 1)
            pcm_data = []
            buffer_size = 960  # 每次处理960个采样点 (60ms at 16kHz)
            
            for i, opus_packet in enumerate(opus_data):
                try:
                    if not opus_packet or len(opus_packet) == 0:
                        continue
                    
                    pcm_frame = decoder.decode(opus_packet, buffer_size)
                    if pcm_frame and len(pcm_frame) > 0:
                        pcm_data.append(pcm_frame)
                        
                except opuslib_next.OpusError as e:
                    print(f"Opus解码错误，跳过数据包 {i}: {e}")
                except Exception as e:
                    print(f"音频处理错误，数据包 {i}: {e}")
            
            return pcm_data
            
        except Exception as e:
            print(f"音频解码过程发生错误: {e}")
            return []

def speech_to_text(opus_data, audio_format):
    file_path = None
    retry_count = 0 

    while retry_count < MAX_RETRIES:
        
        # 合并所有opus数据包
        if audio_format == "pcm":
            pcm_data = opus_data
        else:
            pcm_data = decode_opus(opus_data)
        
        
        if isinstance(pcm_data, (bytes, bytearray)):
            combined_pcm_data = pcm_data
        else:
            combined_pcm_data = b"".join(pcm_data)
       # combined_pcm_data = b"".join(pcm_data)
        start_time = time.time()
        result = model.generate(
                    input=combined_pcm_data,
                    cache={},
                    language="auto",
                    use_itn=True,
                    batch_size_s=60,
        )
        text = rich_transcription_postprocess(result[0]["text"])
      #  print("text:", text)
        return text
      #  break

SAMPLE_RATE = 16000   # 语音识别常用采样率
CHANNELS = 1          # 单声道
DURATION = 5          # 录音秒数


def record_audio(duration=DURATION, sample_rate=SAMPLE_RATE):
    print(f"🎙️ 开始录音 ({duration} 秒)...")
    audio_data = sd.rec(int(duration * sample_rate), samplerate=sample_rate, channels=CHANNELS, dtype='int16')
    sd.wait()  # 等待录音结束
    print("✅ 录音结束")
    return audio_data.tobytes()


def auto_pick_device(kind: str) -> Optional[int]:
    """
    自动挑选一个稳定的设备索引（优先 WASAPI）。
    kind: 'input' 或 'output'
    """
    assert kind in ("input", "output")
    try:
        devices = sd.query_devices()
        hostapis = sd.query_hostapis()
    except Exception as e:
        print(f"枚举设备失败：{e}")
        return None

    # 1) 优先使用 WASAPI HostAPI 的默认设备（如果有）
    wasapi_index = None
    for idx, ha in enumerate(hostapis):
        name = ha.get("name", "")
        if "WASAPI" in name:
            key = (
                "default_input_device"
                if kind == "input"
                else "default_output_device"
            )
            cand = ha.get(key, -1)
            if isinstance(cand, int) and 0 <= cand < len(devices):
                d = devices[cand]
                if (kind == "input" and d["max_input_channels"] > 0) or (
                    kind == "output" and d["max_output_channels"] > 0
                ):
                    wasapi_index = cand
                    break
    if wasapi_index is not None:
        return wasapi_index

    # 2) 退而求其次：根据系统默认（kind）返回的名字匹配 + 优先 WASAPI
    try:
        default_info = sd.query_devices(kind=kind)  # 不会触发 -1
        default_name = default_info.get("name")
    except Exception:
        default_name = None

    scored = []
    for i, d in enumerate(devices):
        if kind == "input":
            ok = d["max_input_channels"] > 0
        else:
            ok = d["max_output_channels"] > 0
        if not ok:
            continue
        host_name = hostapis[d["hostapi"]]["name"]
        score = 0
        if "WASAPI" in host_name:
            score += 5
        if default_name and d["name"] == default_name:
            score += 10
        # 小加分：常见可用端点关键词
        if any(
            k in d["name"]
            for k in [
                "Speaker",
                "扬声器",
                "Realtek",
                "USB",
                "AMD",
                "HDMI",
                "Monitor",
            ]
        ):
            score += 1
        scored.append((score, i))

    if scored:
        scored.sort(reverse=True)
        return scored[0][1]

    # 3) 最后保底：第一个具备通道的设备
    for i, d in enumerate(devices):
        if (kind == "input" and d["max_input_channels"] > 0) or (
            kind == "output" and d["max_output_channels"] > 0
        ):
            return i
    return None

devices = sd.query_devices()
picked_input = auto_pick_device("input")
mic_device_id = picked_input
d = devices[picked_input]
picked_output = auto_pick_device("output")
speaker_device_id = picked_output
d = devices[picked_output]
input_device_info = sd.query_devices(mic_device_id)
device_input_sample_rate = int(input_device_info["default_samplerate"])
frame_duration_sec = AudioConfig.FRAME_DURATION / 1000
device_input_frame_size = int(
    device_input_sample_rate * frame_duration_sec
)
input_resampler = soxr.ResampleStream(
    device_input_sample_rate,
    AudioConfig.INPUT_SAMPLE_RATE,
    AudioConfig.CHANNELS,
    dtype="int16",
    quality="QQ",
)
resample_input_buffer = deque()
def process_input_resampling(audio_data):
    """
    输入重采样到16kHz.
    """
    try:
        resampled_data = input_resampler.resample_chunk(audio_data, last=False)
        if len(resampled_data) > 0:
            resample_input_buffer.extend(resampled_data.astype(np.int16))

        expected_frame_size = AudioConfig.INPUT_FRAME_SIZE
        if len(resample_input_buffer) < expected_frame_size:
            return None

        frame_data = []
        for _ in range(expected_frame_size):
            frame_data.append(resample_input_buffer.popleft())

        return np.array(frame_data, dtype=np.int16)

    except Exception as e:
        print(f"输入重采样失败: {e}")
        return None

def input_callback(indata, frames, time_info, status):
    """
    录音回调，硬件驱动调用 处理流程：原始音频 -> 重采样16kHz -> 编码发送 + 唤醒词检测.
    """
    if status and "overflow" not in str(status).lower():
        print(f"输入流状态: {status}")



    try:
        audio_data = indata.copy().flatten()
        
        

        # 重采样到16kHz（如果设备不是16kHz）
        if input_resampler is not None:
            audio_data = process_input_resampling(audio_data)
            if audio_data is None:
                return



        # 实时编码并发送（不走队列，减少延迟）
        if (
            self._encoded_audio_callback
            and len(audio_data) == AudioConfig.INPUT_FRAME_SIZE
        ):
            try:
                pcm_data = audio_data.astype(np.int16).tobytes()
                encoded_data = self.opus_encoder.encode(
                    pcm_data, AudioConfig.INPUT_FRAME_SIZE
                )
                if encoded_data:
                    self._encoded_audio_callback(encoded_data)
            except Exception as e:
                logger.warning(f"实时录音编码失败: {e}")

        # 同时提供给唤醒词检测（走队列）
        #self._put_audio_data_safe(self._wakeword_buffer, audio_data.copy())

    # except Exception as e:
    #     logger.error(f"输入回调错误: {e}")

def record_audio_stream():

    
    
    
    
    
    # input_stream = sd.InputStream(
    #             device=mic_device_id,  # None=系统默认；或固定索引
    #             samplerate=device_input_sample_rate,
    #             channels=AudioConfig.CHANNELS,
    #             dtype=np.int16,
    #             blocksize=device_input_frame_size,
    #             callback=input_callback,
    #             finished_callback=self._input_finished_callback,
    #             latency="low",
    #         )

    print("**")           
                 


def main():
    
    
    # # 录音
    # pcm_bytes = record_audio()

    # # 调用语音识别函数（假设是PCM数据）
    # result = speech_to_text(opus_data=pcm_bytes, audio_format="pcm")

    # print("🗣️ 识别结果：", result)
    record_audio_stream()


    


if __name__ == "__main__":
    main()