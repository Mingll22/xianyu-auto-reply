"""
浏览器特征和反检测脚本

提供随机浏览器特征生成和反检测JavaScript脚本
复刻原始 utils/xianyu_slider_stealth.py 中的浏览器特征相关逻辑
"""
from __future__ import annotations

import json
import random
from typing import Any, Dict

from common.utils.goofish_browser_identity import browser_user_agent


def get_random_browser_features() -> Dict[str, Any]:
    """获取随机浏览器特征"""
    # 随机选择窗口大小（使用更大的尺寸以适应最大化）
    window_sizes = [
        "1920,1080", "1920,1200", "2560,1440", "1680,1050", "1600,900"
    ]

    # 随机选择语言
    languages = [
        ("zh-CN", "zh-CN,zh;q=0.9,en;q=0.8"),
        ("zh-CN", "zh-CN,zh;q=0.9"),
        ("zh-CN", "zh-CN,zh;q=0.8,en;q=0.6")
    ]

    window_size = random.choice(window_sizes)
    lang, accept_lang = random.choice(languages)
    # HTTP token、IM 注册和浏览器上下文必须保持同一个 Chrome 主版本；
    # 随机伪造多个陈旧版本会形成自相矛盾的风控指纹。
    user_agent = browser_user_agent()

    # 解析窗口大小
    width, height = map(int, window_size.split(','))

    return {
        'window_size': window_size,
        'lang': lang,
        'accept_lang': accept_lang,
        'user_agent': user_agent,
        'locale': lang,
        'viewport_width': width,
        'viewport_height': height,
        'device_scale_factor': random.choice([1.0, 1.25, 1.5]),
        'is_mobile': False,
        'has_touch': False,
        'timezone_id': 'Asia/Shanghai'
    }


def get_stealth_script(browser_features: Dict[str, Any]) -> str:
    """返回小而一致的浏览器补丁。

    旧实现随机改写 Canvas、Audio、WebGL、时间、插件和 UA，反而会让同一个
    Chromium 页面暴露互相矛盾的原生/伪造属性。这里只移除自动化标志，并仅在
    Chromium 没有暴露 PDF 插件时补一个具备原生原型链的最小 PluginArray。
    容器只能使用 SwiftShader 时，WebGL 对外投影为稳定的 Windows ANGLE 硬件
    渲染器，避免 UA/平台是 Windows、渲染器却是容器软件设备的矛盾指纹。
    """
    user_agent = json.dumps(str(browser_features["user_agent"]), ensure_ascii=False)
    return f"""
        (() => {{
            try {{ delete Object.getPrototypeOf(navigator).webdriver; }} catch (e) {{}}

            const automationKeys = [
                'webdriver', '__webdriver_script_fn', '__webdriver_evaluate',
                '__webdriver_unwrapped', '__fxdriver_evaluate', '__driver_evaluate',
                '__webdriver_script_func', '_selenium', '_phantom', 'callPhantom',
                'phantom', 'playwright', '__playwright', '__pw_manual',
                '__pw_original', '__PW_inspect'
            ];
            for (const key of automationKeys) {{
                try {{ delete globalThis[key]; }} catch (e) {{}}
            }}

            if (!globalThis.chrome) {{
                Object.defineProperty(globalThis, 'chrome', {{
                    value: {{ app: {{}}, csi() {{}}, loadTimes() {{}}, runtime: {{}} }},
                    configurable: true
                }});
            }}

            try {{
                if (!navigator.plugins || navigator.plugins.length === 0) {{
                    const makePlugin = (name, filename, description) => {{
                        const plugin = Object.create(Plugin.prototype);
                        Object.defineProperties(plugin, {{
                            name: {{ value: name, enumerable: true }},
                            filename: {{ value: filename, enumerable: true }},
                            description: {{ value: description, enumerable: true }},
                            length: {{ value: 0, enumerable: true }}
                        }});
                        return plugin;
                    }};
                    const entries = [
                        makePlugin('PDF Viewer', 'internal-pdf-viewer', 'Portable Document Format'),
                        makePlugin('Chrome PDF Viewer', 'internal-pdf-viewer', 'Portable Document Format')
                    ];
                    const plugins = Object.create(PluginArray.prototype);
                    Object.defineProperty(plugins, 'length', {{ value: entries.length }});
                    entries.forEach((entry, index) => {{
                        Object.defineProperty(plugins, index, {{ value: entry, enumerable: true }});
                        Object.defineProperty(plugins, entry.name, {{ value: entry }});
                    }});
                    Object.defineProperties(plugins, {{
                        item: {{ value: index => entries[index] || null }},
                        namedItem: {{ value: name => entries.find(entry => entry.name === name) || null }},
                        refresh: {{ value: () => undefined }}
                    }});
                    Object.defineProperty(navigator, 'plugins', {{
                        get: () => plugins,
                        configurable: true
                    }});
                }}
            }} catch (e) {{}}

            try {{
                const patchWebGL = prototype => {{
                    if (!prototype || !prototype.getParameter) return;
                    const original = prototype.getParameter;
                    prototype.getParameter = new Proxy(original, {{
                        apply(target, thisArg, args) {{
                            if (args[0] === 37445) return 'Google Inc. (NVIDIA)';
                            if (args[0] === 37446) {{
                                return 'ANGLE (NVIDIA, NVIDIA GeForce GTX 1660 SUPER '
                                    + 'Direct3D11 vs_5_0 ps_5_0, D3D11)';
                            }}
                            return Reflect.apply(target, thisArg, args);
                        }}
                    }});
                }};
                patchWebGL(globalThis.WebGLRenderingContext?.prototype);
                patchWebGL(globalThis.WebGL2RenderingContext?.prototype);
            }} catch (e) {{}}

            // Playwright 启动层已设置同一 UA；这里只保证旧 profile/init script 不覆盖它。
            try {{
                if (navigator.userAgent !== {user_agent}) {{
                    Object.defineProperty(navigator, 'userAgent', {{
                        get: () => {user_agent},
                        configurable: true
                    }});
                }}
            }} catch (e) {{}}
        }})();
    """

