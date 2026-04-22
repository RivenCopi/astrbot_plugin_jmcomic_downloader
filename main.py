import asyncio
import os
import re
import shutil
import zipfile
import threading
import json
import sys
from datetime import datetime
from pathlib import Path
from typing import AsyncGenerator, Optional, List, Tuple, Dict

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
except ImportError:
    pyzipper = None


@register("jmcomic_downloader", "RivenCopi", "JMComic 漫画下载器", "2.0.0")
class JMComicDownloader(Star):
    """AstrBot 插件：通过 /jm 指令下载禁漫天堂漫画，支持合并转发与加密压缩。"""

    MERGE_LIMIT = 99  # QQ 合并转发单次上限

    def __init__(self, context: Context, config: AstrBotConfig):
        super().__init__(context)
        self.config = config or {}
        self.data_dir: Optional[Path] = None
        self.debug_mode = False  # 调试模式标志

    async def initialize(self):
        try:
            self.data_dir = Path(
                StarTools.get_data_dir("astrbot_plugin_jmcomic_downloader")
            )
        except Exception:
            self.data_dir = Path("./jmcomic_data")
        self.data_dir.mkdir(parents=True, exist_ok=True)
        logger.info(f"JMComic 插件已初始化，数据目录: {self.data_dir}")
        if jmcomic is None:
            logger.error("jmcomic 库未安装，请执行 pip install jmcomic")

    async def terminate(self):
        pass

    # ═══════════════════════════ 配置读取 ═══════════════════════════

    def _cfg(self, section: str, key: str, default=None):
        """读取嵌套配置 config[section][key]"""
        try:
            sec = self.config.get(section, {})
            return sec.get(key, default) if isinstance(sec, dict) else default
        except Exception:
            return default

    # ═══════════════════════════ 参数解析 ═══════════════════════════

    @staticmethod
    def _parse_args(text: str) -> Tuple[Optional[int], List[int]]:
        """
        解析 /jm 参数。
        Returns: (album_id, chapter_indices_1based)
        支持:
          /jm 123456
          /jm 123456 p1 p2 p3
          /jm 123456 p2-p5
        """
        parts = text.strip().split()
        if not parts:
            return None, []

        # album_id: 第一个 token 中的 5~7 位数字
        m = re.search(r"(\d{5,7})", parts[0])
        album_id = int(m.group(1)) if m else None
        if album_id is None:
            return None, []

        # 章节参数
        chapters: List[int] = []
        for tok in parts[1:]:
            tok = tok.strip().lower()
            if not tok.startswith("p"):
                continue
            body = tok[1:]  # 去掉 'p'
            if "-" in body:
                # p2-p5 或 p2-5
                segs = body.replace("p", "").split("-", 1)
                try:
                    lo, hi = int(segs[0]), int(segs[1])
                    chapters.extend(range(lo, hi + 1))
                except ValueError:
                    pass
            else:
                try:
                    chapters.append(int(body))
                except ValueError:
                    pass

        return album_id, sorted(set(c for c in chapters if c > 0))

    # ═══════════════════════════ 路径 / 文件工具 ═══════════════════════════

    @staticmethod
    def _file_uri(p: Path) -> str:
        """转为 file:/// URI"""
        return "file:///" + str(p.resolve()).replace("\\", "/")

    @staticmethod
    def _image_num(p: Path) -> int:
        """从文件名提取页码（取最后一组数字）"""
        nums = re.findall(r"(\d+)", p.stem)
        return int(nums[-1]) if nums else 0

    @classmethod
    def _collect_images(cls, directory: Path) -> List[Path]:
        """递归收集目录下所有图片，按页码排序"""
        exts = {".jpg", ".jpeg", ".png", ".gif", ".webp"}
        if not directory.exists():
            return []
        imgs = [
            f
            for f in directory.rglob("*")
            if f.is_file()
            and f.suffix.lower() in exts
            and not f.name.startswith(".")
        ]
        return sorted(imgs, key=cls._image_num)

    def _album_dir(self, aid: int) -> Path:
        return self.data_dir / f"JM{aid}"

    def _chapter_dir(self, aid: int, ch: int) -> Path:
        return self._album_dir(aid) / f"Chapter{ch}"

    # ═══════════════════════════ jmcomic option 创建 ═══════════════════════════

    def _parse_cookies(self, raw: str) -> dict:
        """解析 Cookie 字符串或 JSON"""
        if not raw:
            return {}
        raw = raw.strip()
        if not raw:
            return {}
        
        # 尝试 JSON
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, dict):
                return parsed
        except Exception:
            pass

        # 尝试 key=value
        cookies = {}
        parts = re.split(r"[;,\n]", raw)
        for part in parts:
            part = part.strip()
            if not part:
                continue
            if "=" in part:
                k, v = part.split("=", 1)
                cookies[k.strip()] = v.strip()
            elif ":" in part:
                k, v = part.split(":", 1)
                cookies[k.strip()] = v.strip()
            else:
                # 兼容 AVS=xyz 只有值的形式
                cookies["AVS"] = part
        return cookies

    def _create_option(self, target_dir: Path):
        """
        创建 jmcomic option。使用默认配置避免配置错误。
        """
        if jmcomic is None:
            raise RuntimeError("jmcomic 未安装")

        try:
            # 使用 JmOption.default()，这是最稳定的方式
            opt = jmcomic.JmOption.default()
        except Exception as e:
            logger.error(f"创建 JmOption.default() 失败: {e}", exc_info=True)
            raise RuntimeError("无法为 jmcomic 创建 option")

        # 只设置 base_dir，不修改 rule 规则
        target_dir.mkdir(parents=True, exist_ok=True)
        try:
            if hasattr(opt, "dir_rule") and hasattr(opt.dir_rule, "base_dir"):
                opt.dir_rule.base_dir = str(target_dir)
                logger.debug(f"设置下载目录: {target_dir}")
            else:
                logger.warning("jmcomic JmOption 结构不包含 dir_rule.base_dir，无法设置下载目录")
        except Exception as e:
            logger.debug(f"设置 dir_rule 失败: {e}")

        return opt



    # ═══════════════════════════ 远程信息查询 ═══════════════════════════

    def _fetch_album_info_sync(self, aid: int) -> Optional[dict]:
        """同步获取漫画信息 (章节列表、标题等)"""
        try:
            opt = jmcomic.JmOption.default()
            cl = opt.new_jm_client()
            album = cl.get_album_detail(str(aid))

            chapters = []
            for idx, photo in enumerate(album, 1):
                chapters.append(
                    {"index": idx, "photo_id": str(photo.photo_id)}
                )

            return {
                "title": getattr(album, "title", "") or f"JM{aid}",
                "chapters": chapters,
                "page_count": getattr(album, "page_count", None),
            }
        except Exception as e:
            logger.error(f"获取 JM{aid} 信息失败: {e}", exc_info=True)
            return None

    def _fetch_page_counts_sync(self, chapters: List[dict]) -> Dict[int, int]:
        """同步获取各章页数 → {chapter_index: page_count}"""
        result: Dict[int, int] = {}
        try:
            opt = jmcomic.JmOption.default()
            cl = opt.new_jm_client()
            for ch in chapters:
                try:
                    photo = cl.get_photo_detail(ch["photo_id"])
                    result[ch["index"]] = sum(1 for _ in photo)
                except Exception:
                    result[ch["index"]] = 0
        except Exception as e:
            logger.error(f"获取章节页数失败: {e}", exc_info=True)
        return result

    # ═══════════════════════════ 下载 ═══════════════════════════

    def _download_one_chapter_sync(
        self, aid: int, ch_idx: int, photo_id: str
    ) -> List[Path]:
        """
        同步下载一个章节。
        参考 main_old.py 的 _download_album_sync 逻辑，确保只在目标目录收集图片。
        """
        ch_dir = self._chapter_dir(aid, ch_idx)
        ch_dir.mkdir(parents=True, exist_ok=True)

        logger.info(f"开始下载 JM{aid} 第{ch_idx}章 (photo_id={photo_id}) 到 {ch_dir}")

        try:
            option = self._create_option(ch_dir)
        except Exception as e:
            logger.error(f"构建 jmcomic option 失败: {e}", exc_info=True)
            return []

        image_paths = []
        try:
            # 执行下载
            jm_fn = getattr(jmcomic, "download_photo", None)
            if jm_fn is None:
                logger.error("jmcomic.download_photo() 不可用")
                raise RuntimeError("jmcomic.download_photo 不存在")

            logger.debug(f"调用 jmcomic.download_photo(photo_id={photo_id})")
            result = jm_fn(photo_id, option)

            # 尝试从返回值提取 downloader 对象
            dler = None
            try:
                if isinstance(result, tuple) and len(result) == 2:
                    dler = result[1]
                elif isinstance(result, set):
                    for item in result:
                        if isinstance(item, tuple) and len(item) == 2:
                            dler = item[1]
                            break
            except Exception:
                logger.debug("解析 jmcomic.download_photo 返回值时出错", exc_info=True)

            # 从 downloader.download_success_dict 中提取已成功下载的文件
            if dler is not None and hasattr(dler, 'download_success_dict'):
                for alb, photo_dict in dler.download_success_dict.items():
                    for photo, images in photo_dict.items():
                        for tup in images:
                            try:
                                p = tup[0]
                                if p is not None:
                                    image_paths.append(str(p))
                            except Exception:
                                logger.debug("解析 download_success_dict 中的图片路径失败", exc_info=True)
                if self.debug_mode:
                    logger.debug(f"从 downloader.download_success_dict 中收集到 {len(image_paths)} 张图片")

        except jmcomic.PartialDownloadFailedException as e:
            # 部分下载失败，但已下载的文件保留
            logger.warning(f"JM{aid} 部分下载失败: {e}")
            if not image_paths:
                image_paths = self._collect_images(ch_dir)
        except Exception as e:
            logger.error(f"JM{aid} 第{ch_idx}章下载异常: {e}", exc_info=True)
            if not image_paths:
                image_paths = self._collect_images(ch_dir)

        # 如果未从 downloader 收集到图片，使用 ch_dir 扫描（仅限目标目录）
        if not image_paths:
            logger.debug(f"downloader 未返回已保存图片路径，扫描目标目录: {ch_dir}")
            image_paths = self._collect_images(ch_dir)
            if self.debug_mode:
                logger.debug(f"从 ch_dir 扫描到 {len(image_paths)} 张图片")

        if image_paths:
            logger.info(f"JM{aid} 第{ch_idx}章: 完成下载，共 {len(image_paths)} 张图片")
        else:
            logger.warning(f"JM{aid} 第{ch_idx}章: 未能收集到任何图片")

        return sorted(image_paths, key=self._image_num) if image_paths else []

    # ═══════════════════════════ 合并转发发送 ═══════════════════════════

    async def _send_forward(
        self,
        event: AstrMessageEvent,
        images: List[Path],
        aid: int,
        ch_idx: int,
    ):
        """
        以合并转发方式发送一章的图片。
        单条消息 = 页码文本 + 图片，超过 MERGE_LIMIT 自动分批。
        """
        if not images:
            return

        merge_size = min(
            int(self._cfg("send", "merge_size", 99) or 99),
            self.MERGE_LIMIT,
        )
        total = len(images)
        batches = (total + merge_size - 1) // merge_size

        for b in range(batches):
            batch = images[b * merge_size : (b + 1) * merge_size]

            nodes = Nodes([])
            sid = event.get_self_id()

            for img in batch:
                num = self._image_num(img)
                nodes.nodes.append(
                    Node(
                        uin=sid,
                        name="吉米",
                        content=[
                            Plain(str(num)),
                            Image(self._file_uri(img)),
                        ],
                    )
                )

            label = f"({b + 1}/{batches})" if batches > 1 else ""
            try:
                await event.send(event.chain_result([nodes]))
                logger.info(
                    f"JM{aid} 第{ch_idx}章{label} 转发成功 ({len(batch)}页)"
                )
                if b < batches - 1:
                    await asyncio.sleep(1)
            except Exception as e:
                logger.error(f"合并转发发送失败: {e}")
                try:
                    await event.send(
                        event.plain_result(
                            f"⚠️ JM{aid} 第{ch_idx}章{label} "
                            f"发送失败（可能触发腾讯风控）"
                        )
                    )
                except Exception:
                    pass

    # ═══════════════════════════ 压缩包 ═══════════════════════════

    @staticmethod
    def _zip_filename(aid: int, suffix: str, pwd: str) -> str:
        """
        构建压缩包文件名。
        例: 吉米123456_1解压{114514}密码.zip
        """
        name = f"吉米{aid}"
        if suffix:
            name += suffix
        if pwd:
            name += f"解压{{{pwd}}}密码"
        return name + ".zip"

    def _write_zip(self, images: List[Path], out_path: Path, pwd: str):
        """写入 zip 文件（支持 AES 加密）"""
        out_path.parent.mkdir(parents=True, exist_ok=True)

        if pwd and pyzipper:
            with pyzipper.AESZipFile(
                str(out_path),
                "w",
                compression=pyzipper.ZIP_DEFLATED,
                encryption=pyzipper.WZ_AES,
            ) as zf:
                zf.setpassword(pwd.encode("utf-8"))
                for i, img in enumerate(images, 1):
                    zf.write(str(img), f"{i:05d}_{img.name}")
        else:
            if pwd and not pyzipper:
                logger.warning("pyzipper 未安装，创建无密码压缩包")
            with zipfile.ZipFile(
                str(out_path), "w", zipfile.ZIP_DEFLATED
            ) as zf:
                for i, img in enumerate(images, 1):
                    zf.write(str(img), f"{i:05d}_{img.name}")

    async def _send_zip_file(
        self, event: AstrMessageEvent, path: Path
    ) -> bool:
        """发送压缩包（带重试）"""
        retries = int(self._cfg("send", "retry_count", 3) or 3)
        for attempt in range(retries):
            try:
                await event.send(
                    event.chain_result(
                        [File(file=self._file_uri(path), name=path.name)]
                    )
                )
                logger.info(f"压缩包发送成功: {path.name}")
                return True
            except Exception as e:
                if attempt < retries - 1:
                    delay = 2**attempt
                    logger.warning(
                        f"发送压缩包失败 ({attempt + 1}/{retries}): {e}"
                    )
                    await asyncio.sleep(delay)
                else:
                    logger.error(f"压缩包发送最终失败: {e}")
                    try:
                        await event.send(
                            event.plain_result(
                                f"⚠️ {path.name} 发送失败"
                                f"（可能触发腾讯风控）\n文件已保存在本地"
                            )
                        )
                    except Exception:
                        pass
                    return False

    # ═══════════════════════════ 主指令 ═══════════════════════════

    @filter.command("jm")
    async def handle_jm(
        self, event: AstrMessageEvent, arg: str
    ) -> AsyncGenerator[MessageEventResult, None]:
        """JMComic 漫画下载 - /jm <JM号> [p章节号...]"""
        if jmcomic is None:
            yield event.plain_result("❌ jmcomic 库未安装，请联系管理员")
            return

        aid, ch_list = self._parse_args(arg)
        if aid is None:
            yield event.plain_result(
                "📝 用法:\n"
                "/jm 123456          下载整个漫画\n"
                "/jm 123456 p1       下载第1章\n"
                "/jm 123456 p1 p2    下载第1、2章\n"
                "/jm 123456 p1-p5    下载第1~5章"
            )
            return

        max_count = int(self._cfg("download", "max_count", 250))
        use_cache = bool(self._cfg("download", "use_cache", True))
        enable_zip = bool(self._cfg("compress", "enable", True))
        encrypt = bool(self._cfg("compress", "encrypt", True))
        pwd = str(self._cfg("compress", "password", "114514")) if encrypt else ""

        loop = asyncio.get_event_loop()

        # ── 1. 获取漫画信息 ──────────────────────────────────
        yield event.plain_result(f"🔍 正在查询 JM{aid} ...")
        info = await loop.run_in_executor(
            None, self._fetch_album_info_sync, aid
        )
        if info is None:
            yield event.plain_result(
                f"❌ 无法获取 JM{aid} 的信息，请检查JM号"
            )
            return

        all_chapters = info["chapters"]
        total_ch = len(all_chapters)
        yield event.plain_result(f"📖 {info['title']}\n📑 共 {total_ch} 章")

        # ── 2. 确定目标章节 ──────────────────────────────────
        if ch_list:
            bad = [c for c in ch_list if c < 1 or c > total_ch]
            if bad:
                yield event.plain_result(
                    f"❌ 无效章节 {bad}（共 {total_ch} 章）"
                )
                return
            targets = [c for c in all_chapters if c["index"] in ch_list]
        else:
            targets = list(all_chapters)

        # ── 3. 下载上限检查（多章时） ──────────────────────
        if len(targets) > 1:
            total_pages = info.get("page_count")
            need_detail = total_pages is None or total_pages > max_count

            if need_detail:
                yield event.plain_result("📊 正在检查各章页数...")
                pages = await loop.run_in_executor(
                    None, self._fetch_page_counts_sync, targets
                )

                # 单章超限 → 取消整个操作
                for ch in targets:
                    pp = pages.get(ch["index"], 0)
                    if pp > max_count:
                        yield event.plain_result(
                            f"❌ 第{ch['index']}章有 {pp} 页，"
                            f"超过上限 {max_count}\n"
                            f"请用 /jm {aid} p{ch['index']} 单独下载"
                        )
                        return

                # 累加检查 → 下载能装下的部分
                accepted = []
                cumulative = 0
                for ch in targets:
                    pp = pages.get(ch["index"], 0)
                    if cumulative + pp > max_count and accepted:
                        break
                    accepted.append(ch)
                    cumulative += pp

                if len(accepted) < len(targets):
                    skipped_idx = [
                        c["index"] for c in targets if c not in accepted
                    ]
                    yield event.plain_result(
                        f"⚠️ 超出上限 {max_count} 页\n"
                        f"共 {len(targets)} 章，下载前 "
                        f"{len(accepted)} 章 ({cumulative}页)\n"
                        f"剩余 {skipped_idx} 请另行下载"
                    )
                    targets = accepted

        # ── 4. 逐章: 下载 → 转发 → 压缩 ─────────────────
        done_indices: List[int] = []
        chapter_zips: List[Tuple[int, Path]] = []

        for ch in targets:
            idx, pid = ch["index"], ch["photo_id"]
            ch_dir = self._chapter_dir(aid, idx)

            # 缓存检查
            cached = self._collect_images(ch_dir) if use_cache else []
            if cached:
                yield event.plain_result(
                    f"📦 第{idx}章 使用缓存 ({len(cached)}页)"
                )
                images = cached
            else:
                yield event.plain_result(f"⏬ 正在下载第{idx}章...")
                images = await loop.run_in_executor(
                    None, self._download_one_chapter_sync, aid, idx, pid
                )
                if not images:
                    yield event.plain_result(f"❌ 第{idx}章下载失败")
                    continue
                yield event.plain_result(
                    f"✅ 第{idx}章下载完成 ({len(images)}页)"
                )

            done_indices.append(idx)

            # 合并转发
            await self._send_forward(event, images, aid, idx)

            # 章节压缩包（不重复创建）
            if enable_zip:
                zname = self._zip_filename(aid, f"_{idx}", pwd)
                zpath = self._album_dir(aid) / zname
                if not zpath.exists():
                    await loop.run_in_executor(
                        None, self._write_zip, images, zpath, pwd
                    )
                chapter_zips.append((idx, zpath))

        # ── 5. 压缩包发送逻辑 ─────────────────────────────
        if enable_zip and done_indices:
            if len(chapter_zips) > 1:
                # 多章：创建合并压缩包 → 发送 → 删除
                all_imgs: List[Path] = []
                for idx in done_indices:
                    all_imgs.extend(
                        self._collect_images(self._chapter_dir(aid, idx))
                    )

                csuffix = "_" + "_".join(str(i) for i in done_indices)
                cname = self._zip_filename(aid, csuffix, pwd)
                cpath = self._album_dir(aid) / cname

                yield event.plain_result("📦 正在创建合并压缩包...")
                await loop.run_in_executor(
                    None, self._write_zip, all_imgs, cpath, pwd
                )
                await self._send_zip_file(event, cpath)

                # 删除合并压缩包，保留单独压缩
                try:
                    cpath.unlink()
                    logger.info(f"已删除合并压缩包: {cname}")
                except Exception:
                    pass

            elif len(chapter_zips) == 1:
                # 单章: 直接发送该章压缩包
                await self._send_zip_file(event, chapter_zips[0][1])

        yield event.plain_result(f"✅ JM{aid} 处理完毕")