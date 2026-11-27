# 固件补丁：ESP32-S3 内部温度上报（chip_temp_c）

## 目标

App v10 的「设备与系统」卡片新增 **主板温度** 一行，读取 `/api/status` 顶层字段：

```json
"chip_temp_c": 42.3
```

固件未上报或读取失败时，App 显示 `--`，不影响原有功能。

## 测量范围与局限

- 本方案读取 **ESP32-S3 芯片内部温度传感器**，反映芯片结温/模组大概温度。
- 它**不是** AMS1117-3.3 稳压芯片表面温度，也不是 PCB 环境温度；稳压芯片局部烫手时，内部读数可能滞后或不完全同步。
- 若后续要盯稳压芯片/PCB 真实表面温度，需要外接 NTC 热敏电阻或 DS18B20 到空闲 GPIO，再在固件里读 ADC / 1-Wire。
- 内部传感器 L2 档位量程约 `-10 ℃ ~ 80 ℃`，超量程时读取失败，App 显示 `--`。

## 修改文件

固件仓库：`hypery11/flipper-tesla-fsd`

```text
esp32/.firmware/web_dashboard.cpp
```

### 1. 头文件包含

在现有 `#include <errno.h>` 后追加：

```cpp
#if defined(CONFIG_IDF_TARGET_ESP32S3) || defined(ARDUINO_ESP32S3_DEV)
#include <driver/temp_sensor.h>
#endif
```

### 2. 在 `build_json()` 之前追加温度读取辅助函数

```cpp
#if defined(CONFIG_IDF_TARGET_ESP32S3) || defined(ARDUINO_ESP32S3_DEV)
static bool  g_chip_temp_ok = false;
static float g_chip_temp_c  = 0.0f;

static void update_chip_temp_c(void) {
    static bool sensor_inited = false;

    if (!sensor_inited) {
        temp_sensor_config_t cfg = TSENS_CONFIG_DEFAULT();
        cfg.dac_offset = TSENS_DAC_L2;  // -10 ℃ ~ 80 ℃，误差约 <1 ℃
        cfg.clk_div = 6;

        if (temp_sensor_set_config(cfg) != ESP_OK ||
            temp_sensor_start() != ESP_OK) {
            return;
        }
        sensor_inited = true;
    }

    float c = 0.0f;
    if (temp_sensor_read_celsius(&c) == ESP_OK) {
        g_chip_temp_c = c;
        g_chip_temp_ok = true;
    }
}
#endif
```

### 3. 在 `build_json()` 的堆内存字段后追加 JSON 字段

找到这一段：

```cpp
j += "\"heap_free\":";     j += (uint32_t)ESP.getFreeHeap();       j += ',';
j += "\"heap_min\":";      j += (uint32_t)ESP.getMinFreeHeap();    j += ',';
```

在其后追加：

```cpp
#if defined(CONFIG_IDF_TARGET_ESP32S3) || defined(ARDUINO_ESP32S3_DEV)
    update_chip_temp_c();
    j += "\"chip_temp_c\":";
    if (g_chip_temp_ok) {
        j += String(g_chip_temp_c, 1);
    } else {
        j += "null";
    }
    j += ',';
#else
    j += "\"chip_temp_c\":null,";
#endif
```

## 自动补丁脚本与云端编译

- `apply-chip-temp-patch.py`：把上面三处改动自动写入固件源码，可重复执行；已存在 `chip_temp_c` 时不会重复打补丁。
- `.github/workflows/build-firmware-temp.yml`：手动触发的云端固件编译流程，拉取上游固件提交 `a0aa1ec347a9057d04d8f740923ea4d0b49b2556`，运行补丁脚本，编译 `waveshare-s3-can` 环境，并上传 `firmware.bin`（Web OTA）与 `firmware-merged.bin`（USB 全量烧录）。

## 本地编译与烧录

在固件 `esp32/` 目录下使用 PlatformIO：

```bash
pio run -e waveshare-s3-can
```

编译完成后按原流程合并/烧录全量镜像。板子启动后访问：

```text
http://192.168.4.1/api/status
```

确认返回中包含：

```json
"chip_temp_c": 42.3
```

## App 侧显示规则

App v10 已按 `chip_temp_c` 预留显示位：

- `< 60 ℃`：绿色；
- `60 ~ 74.9 ℃`：黄色；
- `>= 75 ℃`：红色；
- 字段为 `null` / 缺失：显示 `--`。

## 备注

当前本地 Windows 环境没有 PlatformIO / ESP32 编译链；固件镜像优先由 `.github/workflows/build-firmware-temp.yml` 在云端编译。在新固件烧录前，App 这一行为 `--`，不影响原有功能。
