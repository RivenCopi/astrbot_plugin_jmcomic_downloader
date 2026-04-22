"""
JMComic Downloader (Cosmos Core) - AstrBot JM漫画下载插件

支持搜索、下载禁漫天堂的漫画本子，基于jmcomic库，支持合并转发发送。
"""

import asyncio
import re
from pathlib import Path
from typing import List, Tuple

import astrbot.api.message_components as Comp
from astrbot.api import AstrBotConfig, logger
from astrbot.api.event import AstrMessageEvent, filter
from astrbot.api.star import Context, Star, StarTools, register
from astrbot.core.message.components import Node, Nodes

from .core import (
    DownloadQuotaManager,
    JMAuthManager,
    JMBrowser,
    JMConfigManager,
    JMDownloadManager,
    JMPacker,
)
from .utils import MessageFormatter, generate_album_filename, send_with_recall

# 插件名称常量
PLUGIN_NAME = "jmcomic_downloader"


@register(
    "jmcomic_downloader",
    "GEMILUXVII & RivenCopi",
    "JM漫画下载插件 - 支持搜下载、搜索、合并转发、加密PDF/ZIP打包。由 JM-Cosmos II 强力驱动。",
    "2.6.6",
    "https://github.com/GEMILUXVII/astrbot_plugin_jm_cosmos",
)
class JMComicDownloader(Star):
    """AstrBot JM漫画下载插件 - 合并版"""

    MERGE_LIMIT = 99  # QQ 合并转发单次上限

    def __init__(self, context: Context, config: AstrBotConfig = None):
        super().__init__(context)
        self.config = config

        logger.info("正在初始化 JMComic Downloader (Cosmos Core) 插件...")

        # 获取数据目录
        try:
            self.data_dir = StarTools.get_data_dir(PLUGIN_NAME)
            self.data_dir.mkdir(parents=True, exist_ok=True)
            logger.info(f"数据目录: {self.data_dir}")
        except Exception as e:
            logger.error(f"获取数据目录失败: {e}")
            self.data_dir = Path(__file__).parent / "data"
            self.data_dir.mkdir(parents=True, exist_ok=True)

        # 初始化配置管理器
        self.config_manager = JMConfigManager(config, self.data_dir)

        # 初始化下载管理器
        self.download_manager = JMDownloadManager(self.config_manager)

        # 初始化浏览查询器
        self.browser = JMBrowser(self.config_manager)

        # 初始化认证管理器
        self.auth_manager = JMAuthManager(self.config_manager)

        # 初始化下载配额管理器
        self.quota_manager = DownloadQuotaManager(self.data_dir / "quota.db")

        # 调试模式
        self.debug_mode = self.config_manager.debug_mode
        if self.debug_mode:
            logger.warning("调试模式已启用")

        logger.info("插件初始化完成")

    def _check_permission(self, event: AstrMessageEvent) -> tuple[bool, str]:
        """检查用户权限"""
        user_id = event.get_sender_id()
        group_id = event.get_group_id()

        # 检查管理员权限
        if not self.config_manager.is_admin(user_id):
            return False, MessageFormatter.format_error("permission")

        # 检查群启用状态
        if group_id and not self.config_manager.is_group_enabled(group_id):
            return False, MessageFormatter.format_error("group_disabled")

        return True, ""

    # ═══════════════════════════ 合并转发相关工具 ═══════════════════════════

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

    async def _send_forward(
        self,
        event: AstrMessageEvent,
        images: List[Path],
        title: str,
    ):
        """以合并转发方式发送图片"""
        if not images:
            return

        merge_size = min(
            int(self.config.get("merge_size", 99) or 99),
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
                            Comp.Plain(f"页码: {num}"),
                            Comp.Image(file=str(img)), # jm_cosmos uses Comp.Image(file=str(path))
                        ],
                    )
                )

            label = f"({b + 1}/{batches})" if batches > 1 else ""
            try:
                await event.send(event.chain_result([nodes]))
                logger.info(f"{title} {label} 转发成功 ({len(batch)}页)")
                if b < batches - 1:
                    await asyncio.sleep(1)
            except Exception as e:
                logger.error(f"合并转发发送失败: {e}")
                await event.send(event.plain_result(f"⚠️ {title} {label} 发送失败（合并转发受限）"))

    # ═══════════════════════════ 指令处理 ═══════════════════════════

    @filter.command("jmhelp")
    async def help_command(self, event: AstrMessageEvent):
        """显示帮助信息"""
        yield event.plain_result(MessageFormatter.format_help())

    @filter.command("jm")
    async def download_album_command(
        self, event: AstrMessageEvent, album_id: str = None
    ):
        """下载指定ID的漫画本子"""
        # 权限检查
        has_perm, error_msg = self._check_permission(event)
        if not has_perm:
            yield event.plain_result(error_msg)
            return

        if album_id is None:
            yield event.plain_result("❌ 请提供本子ID\n用法: /jm <ID>\n示例: /jm 123456")
            return

        album_id = str(album_id).strip()
        if not album_id.isdigit():
            yield event.plain_result(MessageFormatter.format_error("invalid_id"))
            return

        # 配额检查
        user_id = event.get_sender_id()
        limit = self.config_manager.daily_download_limit
        is_admin = str(user_id) in self.config_manager.admin_list
        if limit > 0 and not is_admin:
            can_download, used, total = self.quota_manager.check_quota(user_id, limit)
            if not can_download:
                yield event.plain_result(f"❌ 今日下载次数已达上限 ({used}/{total})\n请明天再试")
                return

        try:
            yield event.plain_result(f"⏳ 开始下载本子 {album_id}，请稍候...")

            # 封面预览
            if self.config_manager.send_cover_preview:
                detail = await self.browser.get_album_detail(album_id)
                if detail:
                    cover_dir = self.config_manager.download_dir / "covers"
                    cover_path = await self.browser.get_album_cover(album_id, cover_dir)
                    if cover_path and cover_path.exists():
                        from astrbot.api.event import MessageChain
                        chain = MessageChain([
                            Comp.Image(file=str(cover_path)),
                            Comp.Plain(MessageFormatter.format_album_info(detail)),
                        ])
                        if self.config_manager.cover_recall_enabled:
                            await send_with_recall(event, chain, self.config_manager.auto_recall_delay)
                        else:
                            yield event.chain_result(chain.chain)
                    else:
                        yield event.plain_result(MessageFormatter.format_album_info(detail))

            # 执行下载
            result = await self.download_manager.download_album(album_id)
            if not result.success:
                yield event.plain_result(MessageFormatter.format_error("download_failed", result.error_message))
                return

            if limit > 0:
                self.quota_manager.consume_quota(user_id)

            # 是否启用合并转发
            enable_forward = self.config.get("enable_forward", True)
            if enable_forward:
                yield event.plain_result(f"📦 正在通过合并转发发送 {result.title}...")
                images = self._collect_images(result.save_path)
                await self._send_forward(event, images, result.title)

            # 打包发送逻辑
            output_name = generate_album_filename(
                album_id=album_id,
                password=self.config_manager.pack_password,
                show_password=self.config_manager.filename_show_password,
            )
            packer = JMPacker(
                pack_format=self.config_manager.pack_format,
                password=self.config_manager.pack_password,
            )
            pack_result = packer.pack(source_dir=result.save_path, output_name=output_name)
            result_msg = MessageFormatter.format_download_result(result, pack_result)

            if pack_result.success and pack_result.output_path and pack_result.format != "none":
                from astrbot.api.event import MessageChain
                file_chain = MessageChain([
                    Comp.Plain(result_msg),
                    Comp.File(name=pack_result.output_path.name, file=str(pack_result.output_path)),
                ])
                if self.config_manager.auto_recall_enabled:
                    await send_with_recall(event, file_chain, self.config_manager.auto_recall_delay)
                else:
                    yield event.chain_result(file_chain.chain)

                if self.config_manager.auto_delete_after_send:
                    JMPacker.cleanup(result.save_path)
                    JMPacker.cleanup(pack_result.output_path)
            else:
                yield event.plain_result(result_msg)

        except Exception as e:
            logger.error(f"下载失败: {e}", exc_info=True)
            yield event.plain_result(MessageFormatter.format_error("download_failed", str(e)))

    @filter.command("jmc")
    async def download_photo_command(
        self, event: AstrMessageEvent, album_id: str = None, chapter_index: str = None
    ):
        """下载指定本子的指定章节"""
        has_perm, error_msg = self._check_permission(event)
        if not has_perm:
            yield event.plain_result(error_msg)
            return

        if album_id is None or chapter_index is None:
            yield event.plain_result("❌ 请提供本子ID和章节序号\n用法: /jmc <本子ID> <章节序号>")
            return

        album_id = str(album_id).strip()
        try:
            chapter_idx = int(chapter_index)
        except ValueError:
            yield event.plain_result("❌ 章节序号必须是数字")
            return

        try:
            yield event.plain_result(f"⏳ 正在获取本子 {album_id} 的第 {chapter_idx} 章节信息...")
            chapter_info = await self.browser.get_photo_id_by_index(album_id, chapter_idx)
            if chapter_info is None:
                yield event.plain_result(f"❌ 无法获取章节信息")
                return

            photo_id, photo_title, total_chapters = chapter_info
            yield event.plain_result(f"📖 找到章节: {photo_title}\n⏳ 开始下载...")

            result = await self.download_manager.download_photo(photo_id)
            if not result.success:
                yield event.plain_result(MessageFormatter.format_error("download_failed", result.error_message))
                return

            # 合并转发
            enable_forward = self.config.get("enable_forward", True)
            if enable_forward:
                yield event.plain_result(f"📦 正在通过合并转发发送 {photo_title}...")
                images = self._collect_images(result.save_path)
                await self._send_forward(event, images, photo_title)

            # 打包发送
            output_name = generate_album_filename(
                album_id=album_id,
                password=self.config_manager.pack_password,
                chapter_idx=chapter_idx,
                show_password=self.config_manager.filename_show_password,
            )
            packer = JMPacker(
                pack_format=self.config_manager.pack_format,
                password=self.config_manager.pack_password,
            )
            pack_result = packer.pack(source_dir=result.save_path, output_name=output_name)
            result_msg = MessageFormatter.format_download_result(result, pack_result)

            if pack_result.success and pack_result.output_path and pack_result.format != "none":
                from astrbot.api.event import MessageChain
                file_chain = MessageChain([
                    Comp.Plain(result_msg),
                    Comp.File(name=pack_result.output_path.name, file=str(pack_result.output_path)),
                ])
                if self.config_manager.auto_recall_enabled:
                    await send_with_recall(event, file_chain, self.config_manager.auto_recall_delay)
                else:
                    yield event.chain_result(file_chain.chain)

                if self.config_manager.auto_delete_after_send:
                    JMPacker.cleanup(result.save_path)
                    JMPacker.cleanup(pack_result.output_path)
            else:
                yield event.plain_result(result_msg)

        except Exception as e:
            logger.error(f"下载章节失败: {e}", exc_info=True)
            yield event.plain_result(MessageFormatter.format_error("download_failed", str(e)))

    # ═══════════════════════════ 其他指令 (透传自 Cosmos) ═══════════════════════════

    @filter.command("jms")
    async def search_command(self, event: AstrMessageEvent, keyword: str = None, page: int = 1):
        """搜索漫画"""
        has_perm, error_msg = self._check_permission(event)
        if not has_perm: yield event.plain_result(error_msg); return
        if keyword is None: yield event.plain_result("❌ 请提供关键词"); return
        try:
            results = await self.browser.search_albums(keyword, page)
            results = results[:self.config_manager.search_page_size]
            yield event.plain_result(MessageFormatter.format_search_results(results, keyword, page))
        except Exception as e:
            yield event.plain_result(MessageFormatter.format_error("network", str(e)))

    @filter.command("jmi")
    async def info_command(self, event: AstrMessageEvent, album_id: str = None):
        """查看本子详情"""
        has_perm, error_msg = self._check_permission(event)
        if not has_perm: yield event.plain_result(error_msg); return
        if album_id is None: yield event.plain_result("❌ 请提供ID"); return
        try:
            detail = await self.browser.get_album_detail(album_id)
            if not detail: yield event.plain_result(MessageFormatter.format_error("not_found")); return
            yield event.plain_result(MessageFormatter.format_album_info(detail))
        except Exception as e:
            yield event.plain_result(MessageFormatter.format_error("network", str(e)))

    @filter.command("jmlogin")
    async def login_command(self, event: AstrMessageEvent, username: str = None, password: str = None):
        """登录JM账号"""
        has_perm, error_msg = self._check_permission(event)
        if not has_perm: yield event.plain_result(error_msg); return
        if username is None or password is None: yield event.plain_result("❌ 请提供用户名密码"); return
        success, message = await self.auth_manager.login(username, password)
        yield event.plain_result(f"{'✅' if success else '❌'} {message}")

    @filter.command("jmstatus")
    async def status_command(self, event: AstrMessageEvent):
        """查看登录状态"""
        has_perm, error_msg = self._check_permission(event)
        if not has_perm: yield event.plain_result(error_msg); return
        is_logged_in = self.auth_manager.is_logged_in()
        user_info = self.auth_manager.get_user_info()
        msg = f"🔐 登录状态: {'已登录' if is_logged_in else '未登录'}"
        if is_logged_in and user_info:
            msg += f"\n👤 用户名: {user_info.get('username', '未知')}\n🌟 会员: {'是' if user_info.get('is_vip') else '否'}"
        yield event.plain_result(msg)