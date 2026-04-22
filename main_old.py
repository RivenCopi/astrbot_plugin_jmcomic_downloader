import asyncio
import os
import re
import zipfile
import json
import sys
from pathlib import Path
from typing import AsyncGenerator, Optional, Tuple, List, Dict
from datetime import datetime

from astrbot.api.event import filter, AstrMessageEvent, MessageEventResult
from astrbot.api.star import Context, Star, register
from astrbot.api import logger
from astrbot.api.message_components import Image, File, Plain
from astrbot.core.message.components import Node, Nodes
from astrbot.core.star.star_tools import StarTools
from astrbot.core.config.astrbot_config import AstrBotConfig

try:
    import jmcomic
except ImportError:
    jmcomic = None
try:
    import pyzipper
except Exception:
    pyzipper = None


@register("jmcomic_downloader", "Author", "JMComic 漫画下载器", "1.0.0")
class JMComicDownloader(Star):
    # 常量
    MAX_FILE_SIZE = 20 * 1024 * 1024  # 20MB
    MERGE_HARD_LIMIT = 99  # QQ 合并转发硬上限
    
    def __init__(self, context: Context, config: AstrBotConfig):
        super().__init__(context)
        self.context = context
        self.config = config or {}
        self.data_dir = None

    async def initialize(self):
        """初始化插件"""
        try:
            self.data_dir = Path(StarTools.get_data_dir("astrbot_plugin_jmcomic_downloader"))
            self.data_dir.mkdir(parents=True, exist_ok=True)
            logger.info(f"JMComic 下载器已初始化: {self.data_dir}")
        except Exception as e:
            logger.error(f"初始化失败: {e}", exc_info=True)
            self.data_dir = Path("./jmcomic_data")
            self.data_dir.mkdir(parents=True, exist_ok=True)

        if jmcomic is None:
            logger.error("jmcomic 库未安装，请执行: pip install jmcomic")

    async def terminate(self):
        """清理资源"""
        pass

    def _get_config(self, section: str, key: str, default=None):
        """读取配置"""
        try:
            sec = self.config.get(section, {})
            if isinstance(sec, dict):
                return sec.get(key, default)
        except Exception:
            pass
        return default

    def _extract_numbers(self, text: str) -> List[int]:
        """从文本中提取所有数字"""
        try:
            return [int(n) for n in re.findall(r'\d+', text)]
        except Exception:
            return []

    def _parse_chapter_arg(self, arg_str: str) -> List[int]:
        """
        解析章节参数
        支持格式:
        - p123 → [123]
        - p1 p2 p3 → [1, 2, 3]
        - p1-p3 → [1, 2, 3]
        """
        chapters = []
        parts = arg_str.split()
        
        for part in parts:
            part = part.lower().strip()
            if not part.startswith('p'):
                continue
            
            part = part[1:]  # 移除 'p'
            
            if '-' in part:
                # 范围: p1-p3
                try:
                    start, end = part.split('-')
                    start, end = int(start.strip()), int(end.strip())
                    chapters.extend(range(start, end + 1))
                except Exception:
                    logger.warning(f"解析范围参数失败: {part}")
            else:
                # 单个: p1
                try:
                    chapters.append(int(part))
                except Exception:
                    logger.warning(f"解析章节参数失败: {part}")
        
        return list(set(chapters))  # 去重

    def _to_file_uri(self, path: Path) -> str:
        """转换为 file:// URI"""
        try:
            resolved = path.resolve()
            posix = str(resolved).replace("\\", "/")
            return "file:///" + posix
        except Exception:
            return str(path)

        """处理 /jm 指令"""
        if jmcomic is None:
            yield event.plain_result("❌ jmcomic 库未安装，请联系管理员安装依赖")
            return

        message_str = event.message_str.strip()
        album_ids = self._extract_numbers(message_str)
        
        if not album_ids:
            yield event.plain_result("📝 使用方式: /jm <数字> 或 /jm 混合文本350234内容")
            return

        album_id = album_ids[0]
        
        try:
            yield event.plain_result(f"⏳ 正在下载漫画 JM{album_id}，请稍候...")
            album_info, image_paths = await self._download_album(album_id)
            
            if not image_paths:
                yield event.plain_result(f"❌ 下载失败或漫画无图片: JM{album_id}")
                return
            
            yield event.plain_result(f"📚 下载完成! 共 {len(image_paths)} 张图片，正在分批发送...")
            
            total_batches = (len(image_paths) + self.batch_size - 1) // self.batch_size
            node_size = int(self._get_config("forward_node_image_count", 8))

            for i in range(0, len(image_paths), self.batch_size):
                batch_images = image_paths[i:i+self.batch_size]
                batch_num = (i // self.batch_size) + 1

                yield event.plain_result(f"📑 第 {batch_num}/{total_batches} 部分 - {len(batch_images)} 张")

                try:
                    def _extract_num(p):
                        try:
                            s = Path(p).stem
                            m = re.search(r'(\d+)', s)
                            return int(m.group(1)) if m else float('inf')
                        except Exception:
                            return float('inf')
                    sorted_batch = sorted(batch_images, key=_extract_num)
                except Exception:
                    sorted_batch = list(batch_images)

                images_components = []
                for img_path in sorted_batch:
                    try:
                        images_components.append(Image(self._to_file_uri(Path(img_path))))
                    except Exception as e:
                        logger.warning(f"处理图片 {img_path} 失败: {str(e)}")

                if not images_components:
                    await asyncio.sleep(0.5)
                    continue

                attempt_node_size = node_size
                sent_ok = False
                while attempt_node_size >= 1 and not sent_ok:
                    try:
                        nodes = Nodes([])
                        self_id = event.get_self_id()
                        for j in range(0, len(images_components), attempt_node_size):
                            chunk = images_components[j:j+attempt_node_size]
                            for img in chunk:
                                nodes.nodes.append(Node(uin=self_id, name="JMComic", content=[img]))

                        yield event.chain_result([nodes])
                        sent_ok = True
                    except Exception as e:
                        logger.warning(f"使用 node_size={attempt_node_size} 发送合并转发失败，准备降级: {e}", exc_info=True)
                        attempt_node_size = max(1, attempt_node_size // 2)
                        await asyncio.sleep(0.4)

                if not sent_ok:
                    all_sent = True
                    for img in images_components:
                        try:
                            yield event.chain_result([img])
                            await asyncio.sleep(0.2)
                        except Exception:
                            all_sent = False
                            break

                    if not all_sent:
                        yield event.plain_result("图片发送遇到问题，建议下载压缩包或降低单次发送张数（batch_size_images）")

                await asyncio.sleep(0.5)
            
            if self.enable_zip:
                zip_path = await self._create_zip_file(album_id, image_paths)
                if zip_path:
                    max_send = int(self._get_config("max_send_file_size_bytes", 20 * 1024 * 1024))
                    send_retries = int(self._get_config("send_retries", 3))
                    backoff_base = float(self._get_config("send_backoff_seconds", 1.0))

                    sent_ok = False
                    for attempt in range(send_retries):
                        try:
                            yield event.chain_result([File(file=self._to_file_uri(Path(zip_path)), name=Path(zip_path).name)])
                            sent_ok = True
                            break
                        except Exception as e:
                            logger.warning(f"尝试发送压缩包失败，第 {attempt+1}/{send_retries} 次: {e}", exc_info=True)
                            await asyncio.sleep(backoff_base * (2 ** attempt))

                    if not sent_ok:
                        try:
                            parts = self._split_into_parts(image_paths, max_send)
                        except Exception:
                            parts = [image_paths]

                        if len(parts) <= 1:
                            yield event.plain_result("📦 压缩包发送失败，尝试逐张发送图片作为回退...")
                            for img in image_paths:
                                try:
                                    yield event.chain_result([Image(self._to_file_uri(Path(img)))])
                                    await asyncio.sleep(0.15)
                                except Exception:
                                    logger.warning(f"逐张发送图片失败: {img}", exc_info=True)
                        else:
                            for idx, part in enumerate(parts, start=1):
                                part_basename = f"{Path(zip_path).stem}_part{idx}{Path(zip_path).suffix}"
                                try:
                                    part_zip = await self._create_zip_file(album_id, part, zip_basename=part_basename)
                                except Exception:
                                    part_zip = None

                                if not part_zip:
                                    for img in part:
                                        try:
                                            yield event.chain_result([Image(self._to_file_uri(Path(img)))])
                                            await asyncio.sleep(0.15)
                                        except Exception:
                                            logger.warning(f"逐张发送图片失败: {img}", exc_info=True)
                                    continue

                                part_sent = False
                                for attempt in range(send_retries):
                                    try:
                                        yield event.chain_result([File(file=self._to_file_uri(Path(part_zip)), name=Path(part_zip).name)])
                                        part_sent = True
                                        break
                                    except Exception as e:
                                        logger.warning(f"发送分卷 {part_basename} 失败，第 {attempt+1}/{send_retries} 次: {e}", exc_info=True)
                                        await asyncio.sleep(backoff_base * (2 ** attempt))

                                if not part_sent:
                                    for img in part:
                                        try:
                                            yield event.chain_result([Image(self._to_file_uri(Path(img)))])
                                            await asyncio.sleep(0.15)
                                        except Exception:
                                            logger.warning(f"逐张发送图片失败: {img}", exc_info=True)
            
            yield event.plain_result(f"✅ JM{album_id} 下载和发送完成!")
            
        except Exception as e:
            logger.error(f"处理 JM{album_id} 时出错: {str(e)}", exc_info=True)
            yield event.plain_result(f"❌ 处理出错: {str(e)}")

    def _extract_numbers(self, text: str) -> list:
        """从文本中提取所有数字"""
        numbers = re.findall(r'\d+', text)
        return numbers

    def _get_config(self, key: str, default=None):
        cfg = self.config or {}
        try:
            if isinstance(cfg, dict):
                if key in cfg:
                    return cfg.get(key)
                ds = cfg.get("download_settings")
                if isinstance(ds, dict) and key in ds:
                    return ds.get(key, default)

            try:
                val = cfg.get(key)
                if val is not None:
                    return val
            except Exception:
                pass

            try:
                ds = cfg.get("download_settings")
                if isinstance(ds, dict) and key in ds:
                    return ds.get(key, default)
            except Exception:
                pass

            try:
                return getattr(cfg, key, default)
            except Exception:
                return default
        except Exception:
            return default

    async def _download_album(self, album_id: str) -> tuple:
        loop = asyncio.get_event_loop()
        try:
            result = await loop.run_in_executor(None, self._download_album_sync, album_id)
            return result
        except Exception as e:
            logger.error(f"下载 JM{album_id} 失败: {str(e)}", exc_info=True)
            raise

    def _download_album_sync(self, album_id: str) -> tuple:
        album_dir = self.download_dir / f"JM{album_id}"
        album_dir.mkdir(exist_ok=True)

        try:
            option = self._build_jm_option()

            try:
                local_images = self._collect_images(album_dir)
                use_cache = bool(self._get_config("use_local_cache", True))
                if local_images and use_cache:
                    try:
                        client = None
                        if hasattr(option, 'build_jm_client'):
                            client = option.build_jm_client()
                        elif hasattr(option, 'new_jm_client'):
                            client = option.new_jm_client()

                        album_meta = None
                        if client is not None:
                            try:
                                album_meta = client.get_album_detail(album_id)
                            except Exception:
                                logger.debug("获取远端 album metadata 失败，继续执行下载检查", exc_info=True)

                        if album_meta is not None and hasattr(album_meta, 'page_count'):
                            if album_meta.page_count == len(local_images):
                                logger.info(f"本地缓存完整且与远端一致（{len(local_images)} 张），跳过下载")
                                album_info = {"title": f"JM{album_id}", "id": album_id, "timestamp": datetime.now().isoformat()}
                                return album_info, local_images
                        else:
                            meta_fp = album_dir / ".jm_meta.json"
                            if meta_fp.exists():
                                try:
                                    meta = json.loads(meta_fp.read_text(encoding='utf-8'))
                                    if meta.get('page_count') == len(local_images):
                                        logger.info(f"本地 meta 指示已完整下载（{len(local_images)} 张），跳过下载")
                                        album_info = {"title": f"JM{album_id}", "id": album_id, "timestamp": datetime.now().isoformat()}
                                        return album_info, local_images
                                except Exception:
                                    logger.debug("读取本地 meta 文件失败，继续下载", exc_info=True)
                    except Exception:
                        logger.debug("本地缓存检查遇到异常，继续下载", exc_info=True)
            except Exception:
                logger.debug("检查本地缓存时发生错误，继续下载", exc_info=True)

            logger.info(f"开始下载 JM{album_id} 到 {album_dir}")
            try:
                jm_fn = getattr(jmcomic, "download_album", None)
                if jm_fn is None:
                    logger.error("jmcomic.download_album() 不可用，jmcomic 可能不是预期版本")
                    raise RuntimeError("jmcomic.download_album 不存在")

                if self.debug_mode:
                    logger.debug(f"调用 jmcomic.download_album，option 类型: {type(option)}")
                result = jm_fn(album_id, option)

                album_obj = None
                dler = None
                try:
                    if isinstance(result, tuple) and len(result) == 2:
                        album_obj, dler = result
                    elif isinstance(result, set):
                        for item in result:
                            if isinstance(item, tuple) and len(item) == 2:
                                album_obj, dler = item
                                break
                except Exception:
                    logger.debug("解析 jmcomic.download_album 返回值时出错", exc_info=True)

                image_paths = []
                try:
                    if dler is not None and hasattr(dler, 'download_success_dict'):
                        for alb, photo_dict in dler.download_success_dict.items():
                            for photo, images in photo_dict.items():
                                for tup in images:
                                    try:
                                        p = tup[0]
                                        if p is not None:
                                            image_paths.append(str(p))
                                    except Exception:
                                        logger.debug("解析 download_success_dict 中的图片路径项失败", exc_info=True)
                        if self.debug_mode:
                            logger.debug(f"从 downloader.download_success_dict 中收集到图片路径: {len(image_paths)} 项")
                except Exception:
                    logger.debug("从 downloader 提取已下载文件路径时出错", exc_info=True)

                # 如果未从 downloader 收集到图片，使用 album_dir 扫描（避免误包含其他专辑）
                if not image_paths:
                    logger.debug("downloader 未返回已保存图片路径，使用 album_dir 扫描")
                    image_paths = self._collect_images(album_dir)
                    if self.debug_mode:
                        logger.debug(f"从 album_dir 扫描到图片: {len(image_paths)} 张")

            except Exception as e:
                logger.error(f"调用 jmcomic.download_album 异常: {e}", exc_info=True)
                try:
                    files = []
                    for p in album_dir.rglob('*'):
                        try:
                            files.append(str(p.relative_to(self.download_dir)))
                        except Exception:
                            files.append(str(p))
                    logger.info(f"下载后目录内容 ({len(files)} 项): {files}")
                except Exception:
                    logger.debug("列出目录内容时出错", exc_info=True)
                raise

            album_info = {
                "title": f"JM{album_id}",
                "id": album_id,
                "timestamp": datetime.now().isoformat()
            }

            try:
                has_images_before = ('image_paths' in locals() and image_paths and len(image_paths) > 0)
            except Exception:
                has_images_before = False

            if not has_images_before:
                image_paths = self._collect_images(album_dir)

            if not image_paths:
                try:
                    details = []
                    for root, dirs, files in os.walk(album_dir):
                        for f in files:
                            fp = Path(root) / f
                            try:
                                details.append({"file": str(fp.relative_to(self.download_dir)), "size": fp.stat().st_size})
                            except Exception:
                                details.append({"file": str(fp), "size": None})
                    logger.warning(f"JM{album_id} 下载后未找到图片，目录详情: {details}")
                except Exception:
                    logger.debug("获取目录详情失败", exc_info=True)

                try:
                    candidates = []
                    try:
                        if hasattr(option, 'dir_rule'):
                            b = getattr(option.dir_rule, 'base_dir', None)
                            if b:
                                candidates.append(Path(b))
                    except Exception:
                        pass

                    try:
                        candidates.append(Path(os.getcwd()))
                    except Exception:
                        pass

                    try:
                        candidates.append(self.download_dir.parent)
                    except Exception:
                        pass

                    try:
                        candidates.append(Path.home())
                    except Exception:
                        pass

                    found = []
                    for cand in candidates:
                        try:
                            if cand and cand.exists():
                                for p in cand.rglob('*'):
                                    if p.suffix.lower() in ('.jpg', '.jpeg', '.png', '.gif', '.webp'):
                                        found.append(str(p))
                                        if len(found) >= 200:
                                            break
                        except Exception:
                            logger.debug(f"扫描候选目录 {cand} 时出错", exc_info=True)
                    if self.debug_mode:
                        logger.debug(f"在候选目录中找到的图片数量: {len(found)}（最多显示200项）")
                    if found and self.debug_mode:
                        logger.debug(f"示例图片路径: {found[:20]}")
                except Exception:
                    logger.debug("候选目录扫描失败", exc_info=True)

            logger.info(f"JM{album_id} 下载完成，共 {len(image_paths)} 张图片")

            try:
                meta_fp = album_dir / ".jm_meta.json"
                meta = {
                    "page_count": len(image_paths),
                    "last_downloaded": datetime.now().isoformat(),
                }
                try:
                    meta_fp.write_text(json.dumps(meta, ensure_ascii=False), encoding='utf-8')
                except Exception:
                    if self.debug_mode:
                        logger.debug("写入 album meta 文件失败", exc_info=True)
            except Exception:
                if self.debug_mode:
                    logger.debug("创建 album meta 时出错", exc_info=True)

            return album_info, image_paths

        except Exception as e:
            logger.error(f"_download_album_sync 失败: {str(e)}", exc_info=True)
            raise

    def _collect_images(self, album_dir: Path) -> list:
        image_extensions = {'.jpg', '.jpeg', '.png', '.gif', '.webp'}
        image_paths = []
        
        for root, dirs, files in os.walk(album_dir):
            for file in sorted(files):
                if Path(file).suffix.lower() in image_extensions:
                    image_paths.append(os.path.join(root, file))
        
        if len(image_paths) > self.max_images:
            logger.warning(f"图片数量 {len(image_paths)} 超过限制 {self.max_images}")
            image_paths = image_paths[:self.max_images]
        
        return image_paths

    def _ensure_option_file(self) -> Path:
        option_path = Path(self.download_dir) / "jm_option.yml"
        if option_path.exists():
            return option_path

        client_impl = str(self._get_config("jm_client_impl", "api"))

        content = f"""client:
  impl: {client_impl}
download:
  image:
    suffix: .jpg
dir_rule:
  base_dir: {self.download_dir.as_posix()}
  rule: Bd / JM{{Aid}}
log: false
"""
        try:
            option_path.write_text(content, encoding="utf-8")
        except Exception as e:
            logger.warning(f"写入 jmcomic option 文件失败: {e}", exc_info=True)
        return option_path

    def _parse_jm_cookies(self) -> dict:
        raw = self._get_config("jm_postman_cookies", "")
        if not raw:
            return {}

        if isinstance(raw, dict):
            return raw

        if isinstance(raw, str):
            s = raw.strip()
            if not s:
                return {}
            try:
                parsed = json.loads(s)
                if isinstance(parsed, dict):
                    return parsed
            except Exception:
                pass

            cookies = {}
            parts = re.split(r'[;,\n]', s)
            for part in parts:
                part = part.strip()
                if not part:
                    continue
                if '=' in part:
                    k, v = part.split('=', 1)
                    cookies[k.strip()] = v.strip()
                elif ':' in part:
                    k, v = part.split(':', 1)
                    cookies[k.strip()] = v.strip()
                else:
                    cookies['AVS'] = part
            return cookies


    def _build_jm_option(self):
        if jmcomic is None:
            raise RuntimeError("jmcomic 未安装")

        opt = None
        opt_source = None

        try:
            if hasattr(jmcomic, "JmOption") and hasattr(jmcomic.JmOption, "default"):
                opt = jmcomic.JmOption.default()
                opt_source = 'JmOption.default()'
        except Exception as e:
            logger.debug(f"JmOption.default() 失败: {e}", exc_info=True)

        if opt is None:
            try:
                if hasattr(jmcomic, "create_option"):
                    opt = jmcomic.create_option()
                    opt_source = 'create_option()'
            except Exception as e:
                logger.debug(f"create_option() 失败: {e}", exc_info=True)

        if opt is None:
            try:
                if hasattr(jmcomic, "create_option_by_file"):
                    option_file = self._ensure_option_file()
                    if self.debug_mode:
                        logger.debug(f"尝试使用 option 文件: {option_file}")
                    opt = jmcomic.create_option_by_file(str(option_file))
                    opt_source = f'create_option_by_file({option_file})'
            except Exception as e:
                logger.debug(f"create_option_by_file() 失败: {e}", exc_info=True)

        if opt is None:
            try:
                if hasattr(jmcomic, "JmOption"):
                    opt = jmcomic.JmOption()
                    opt_source = 'JmOption()'
            except Exception as e:
                logger.debug(f"直接构造 JmOption 失败: {e}", exc_info=True)

        if opt is None:
            raise RuntimeError("无法为 jmcomic 创建 option，请检查 jmcomic 版本与 API")

        try:
            if self.debug_mode:
                logger.debug(f"jm_option 创建成功，来源: {opt_source}")
            if hasattr(opt, 'deconstruct'):
                try:
                    decon = opt.deconstruct()
                    if self.debug_mode:
                        logger.debug(f"option.deconstruct(): {decon}")
                except Exception:
                    if self.debug_mode:
                        logger.debug("调用 opt.deconstruct() 失败", exc_info=True)
        except Exception:
            if self.debug_mode:
                logger.debug("记录 option 来源时出错", exc_info=True)

        try:
            cookies = self._parse_jm_cookies()
            if cookies:
                try:
                    if hasattr(opt, 'update_cookies'):
                        opt.update_cookies(cookies)
                    else:
                        try:
                            opt.client.postman.meta_data.src_dict['cookies'] = cookies
                        except Exception:
                            try:
                                md = opt.client.postman.meta_data
                                if hasattr(md, 'src_dict'):
                                    md.src_dict['cookies'] = cookies
                                else:
                                    md['cookies'] = cookies
                            except Exception:
                                logger.debug("注入 cookies 到 option 的兜底路径失败")
                except Exception as e:
                    logger.debug(f"注入 cookies 失败: {e}", exc_info=True)
        except Exception:
            logger.debug("解析或注入 jm_postman_cookies 时发生错误，但继续使用默认 option")

        return opt

    async def _create_zip_file(self, album_id: str, image_paths: list, zip_basename: Optional[str] = None) -> Optional[str]:
        try:
            zip_encrypt = bool(self._get_config("zip_encrypt", True))
            zip_password = str(self._get_config("zip_password", "114514"))

            if zip_basename:
                zip_filename = zip_basename
            else:
                if zip_encrypt:
                    zip_filename = f"吉米{album_id}-解压{zip_password}密码.zip"
                else:
                    zip_filename = f"JM{album_id}_{datetime.now().strftime('%Y%m%d_%H%M%S')}.zip"

            zip_path = self.download_dir / zip_filename

            loop = asyncio.get_event_loop()
            if zip_encrypt and pyzipper is not None:
                await loop.run_in_executor(None, self._create_encrypted_zip_sync, image_paths, str(zip_path), zip_password)
            else:
                if zip_encrypt and pyzipper is None:
                    logger.warning("未检测到 pyzipper，无法创建加密压缩包，将创建普通压缩包。安装 pyzipper 可启用加密。")
                await loop.run_in_executor(None, self._create_zip_sync, image_paths, str(zip_path))

            logger.info(f"压缩文件创建成功: {zip_path}")
            try:
                meta_fp = (self.download_dir / f"JM{album_id}").resolve() / ".jm_meta.json"
                if meta_fp.exists():
                    try:
                        meta = json.loads(meta_fp.read_text(encoding='utf-8'))
                    except Exception:
                        meta = {}
                else:
                    meta = {}
                meta['zip'] = zip_filename
                try:
                    meta['zip_size'] = zip_path.stat().st_size
                except Exception:
                    meta['zip_size'] = None
                meta['zip_mtime'] = datetime.now().isoformat()
                try:
                    meta_fp.write_text(json.dumps(meta, ensure_ascii=False), encoding='utf-8')
                except Exception:
                    if self.debug_mode:
                        logger.debug("写入 meta 文件失败", exc_info=True)
            except Exception:
                if self.debug_mode:
                    logger.debug("更新 meta 文件时发生错误", exc_info=True)
            return str(zip_path)

        except Exception as e:
            logger.error(f"创建压缩文件失败: {str(e)}", exc_info=True)
            return None

    def _create_zip_sync(self, image_paths: list, zip_path: str):
        try:
            with zipfile.ZipFile(zip_path, 'w', zipfile.ZIP_DEFLATED) as zf:
                for idx, img_path in enumerate(image_paths, 1):
                    try:
                        arcname = f"images/{idx:04d}_{Path(img_path).name}"
                        zf.write(img_path, arcname=arcname)
                    except Exception as e:
                        logger.warning(f"添加文件 {img_path} 到压缩包失败: {str(e)}")
                        
        except Exception as e:
            logger.error(f"_create_zip_sync 失败: {str(e)}", exc_info=True)
            raise

    def _create_encrypted_zip_sync(self, image_paths: list, zip_path: str, password: str):
        if pyzipper is None:
            raise RuntimeError("pyzipper 未安装，无法创建加密压缩包")

        try:
            with pyzipper.AESZipFile(zip_path, 'w', compression=pyzipper.ZIP_DEFLATED, encryption=pyzipper.WZ_AES) as zf:
                zf.setpassword(password.encode('utf-8'))
                for idx, img_path in enumerate(image_paths, 1):
                    try:
                        arcname = f"images/{idx:04d}_{Path(img_path).name}"
                        zf.write(img_path, arcname)
                    except Exception as e:
                        logger.warning(f"添加文件 {img_path} 到加密压缩包失败: {str(e)}")
        except Exception as e:
            logger.error(f"_create_encrypted_zip_sync 失败: {str(e)}", exc_info=True)
            raise

    def _split_into_parts(self, image_paths: list, max_bytes: int) -> list:
        parts = []
        cur = []
        cur_sum = 0

        for p in image_paths:
            try:
                sz = Path(p).stat().st_size
            except Exception:
                sz = 0

            if sz > max_bytes:
                if cur:
                    parts.append(cur)
                    cur = []
                    cur_sum = 0
                parts.append([p])
                continue

            if cur_sum + sz > max_bytes and cur:
                parts.append(cur)
                cur = [p]
                cur_sum = sz
            else:
                cur.append(p)
                cur_sum += sz

        if cur:
            parts.append(cur)

        if not parts:
            parts = [image_paths]

        return parts

    def _to_file_uri(self, p: Path) -> str:
        try:
            resolved = Path(p).resolve()
            path_str = str(resolved).replace("\\", "/")
            return "file:///" + path_str
        except Exception:
            try:
                return str(Path(p))
            except Exception:
                return ""
