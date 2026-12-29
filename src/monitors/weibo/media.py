import asyncio
import json
import re
import shutil
import uuid
from pathlib import Path
from urllib.parse import quote, unquote

import aiohttp
from aiohttp import ClientTimeout
from PIL import Image, ImageOps

from src.core.paths import DATA_DIR
from src.services.avatars import invalidate_avatar, user_directory
from src.services.media import check_pixels, media_io

from .models import (
    WEIBO_VIDEO_COVER_INDEX,
)

POST_IMAGE_TIMEOUT = ClientTimeout(total=20, sock_connect=6, sock_read=10)
POST_IMAGE_HEADERS = {
    "Accept": "image/avif,image/webp,image/apng,image/*,*/*;q=0.8",
    "Referer": "https://weibo.com/",
}


class WeiboMedia:
    def _sanitize_username(self, username: str) -> str:
        """将用户名转换为适合作为文件夹名的安全字符串"""
        return user_directory(username)

    def _get_weibo_data_dir(self) -> Path:
        """获取用于存放微博相关数据的根目录（data/weibo）"""
        data_dir = DATA_DIR / "weibo"
        data_dir.mkdir(parents=True, exist_ok=True)
        return data_dir

    def _sanitize_path_part(self, value: str) -> str:
        """将微博 mid 等动态值转换为安全的单层路径名。"""
        safe_value = re.sub(r"[^0-9A-Za-z._-]", "_", str(value or "")).strip()
        return safe_value.strip(" .") or "0"

    def _same_mid(self, left: object, right: object) -> bool:
        """比较两个 mid，忽略空值和路径安全化差异。"""
        left_mid = self._sanitize_path_part(str(left or ""))
        right_mid = self._sanitize_path_part(str(right or ""))
        return left_mid != "0" and left_mid == right_mid

    def _build_weibo_img_url(self, *parts: str) -> str:
        """构造 /weibo_img 静态图片 URL，路径片段统一做 URL 编码。"""
        return "/weibo_img/" + "/".join(quote(str(part), safe="") for part in parts)

    def _get_post_thumbnail_path(self, image_path: Path) -> Path:
        """正文原图旁边的缩略图路径。"""
        return image_path.with_name(f"{image_path.stem}.thumb.jpg")

    def _make_post_thumbnail(self, image_path: Path, thumb_path: Path) -> bool:
        """为微博正文图片生成列表缩略图；失败不影响原图展示。"""
        try:
            with Image.open(image_path) as img:
                check_pixels(img)
                img = ImageOps.exif_transpose(img)
                img.thumbnail((480, 480), Image.Resampling.LANCZOS)
                if img.mode in ("RGBA", "LA", "P"):
                    bg = Image.new("RGB", img.size, (255, 255, 255))
                    if img.mode == "P":
                        img = img.convert("RGBA")
                    bg.paste(img, mask=img.getchannel("A") if img.mode in ("RGBA", "LA") else None)
                    img = bg
                else:
                    img = img.convert("RGB")
                thumb_path.parent.mkdir(parents=True, exist_ok=True)
                img.save(thumb_path, "JPEG", quality=82, optimize=True)
            return True
        except Exception as e:
            self.logger.debug("生成微博正文图片缩略图失败（已忽略）: %s", e)
            return False

    def _remove_path(self, path: Path) -> None:
        """删除文件或目录；仅用于微博本地图片目录维护。"""
        if not path.exists():
            return
        if path.is_dir():
            shutil.rmtree(path)
        else:
            path.unlink()

    def _parse_post_image_urls(self, raw_images: object) -> list[str]:
        """解析数据库中的微博正文图片 JSON。"""
        if isinstance(raw_images, list):
            values = raw_images
        elif isinstance(raw_images, str) and raw_images.strip():
            try:
                values = json.loads(raw_images)
            except json.JSONDecodeError:
                return []
        else:
            return []
        return [item for item in values if isinstance(item, str) and item]

    def _get_local_post_image_path(self, image_url: str) -> Path | None:
        """将 /weibo_img/... URL 转回本地路径，仅用于检查已保存图片是否存在。"""
        prefix = "/weibo_img/"
        if not isinstance(image_url, str) or not image_url.startswith(prefix):
            return None

        parts = [unquote(part) for part in image_url[len(prefix) :].split("/") if part]
        if not parts or any(
            part in ("", ".", "..") or "\\" in part or "/" in part for part in parts
        ):
            return None

        root = self._get_weibo_data_dir().resolve()
        path = root.joinpath(*parts).resolve()
        try:
            path.relative_to(root)
        except ValueError:
            return None
        return path

    def _local_post_image_exists(self, image_url: str) -> bool:
        """检查数据库图片 URL 对应的本地文件是否还可用。"""
        image_path = self._get_local_post_image_path(image_url)
        return bool(image_path and image_path.is_file() and image_path.stat().st_size > 0)

    def _needs_post_image_retry(self, data: dict, old_info: tuple) -> bool:
        """同一条微博未变化时，判断是否需要补偿下载缺失正文图片。"""
        expected_count = len(data.get("_pic_url_candidates") or [])
        if expected_count <= 0:
            return False

        old_mid = str(old_info[7]) if len(old_info) > 7 else ""
        if self._sanitize_path_part(old_mid) != self._sanitize_path_part(data.get("mid") or "0"):
            return False

        old_images = self._parse_post_image_urls(old_info[8] if len(old_info) > 8 else "")
        available_count = sum(
            1 for image_url in old_images if self._local_post_image_exists(image_url)
        )
        return len(old_images) < expected_count or available_count < min(
            len(old_images), expected_count
        )

    def _needs_retweeted_image_retry(self, data: dict, old_info: tuple) -> bool:
        """同一条微博未变化时，判断是否需要补偿下载被转发微博图片。"""
        expected_count = len(data.get("_retweeted_pic_url_candidates") or [])
        if expected_count <= 0:
            return False

        old_mid = str(old_info[7]) if len(old_info) > 7 else ""
        if self._sanitize_path_part(old_mid) != self._sanitize_path_part(data.get("mid") or "0"):
            return False

        new_retweeted = self._parse_retweeted_status(data.get("转发微博"))
        old_retweeted = self._parse_retweeted_status(old_info[9] if len(old_info) > 9 else "")
        if not new_retweeted or not old_retweeted:
            return False
        if self._sanitize_path_part(new_retweeted.get("mid") or "0") != self._sanitize_path_part(
            old_retweeted.get("mid") or "0"
        ):
            return False

        old_images = self._parse_post_image_urls(old_retweeted.get("images"))
        available_count = sum(
            1 for image_url in old_images if self._local_post_image_exists(image_url)
        )
        return len(old_images) < expected_count or available_count < min(
            len(old_images), expected_count
        )

    def _needs_video_cover_retry(self, data: dict, old_info: tuple) -> bool:
        """同一条视频微博封面缺失时，在后续轮询补偿下载。"""
        if not data.get("_video_cover_url_candidates"):
            return False
        old_mid = str(old_info[7]) if len(old_info) > 7 else ""
        if not self._same_mid(old_mid, data.get("mid")):
            return False
        old_cover = (
            str(old_info[WEIBO_VIDEO_COVER_INDEX] or "")
            if len(old_info) > WEIBO_VIDEO_COVER_INDEX
            else ""
        )
        return not old_cover or not self._local_post_image_exists(old_cover)

    def _needs_retweeted_video_cover_retry(self, data: dict, old_info: tuple) -> bool:
        """同一条被转发视频的封面缺失时补偿下载。"""
        if not data.get("_retweeted_video_cover_url_candidates"):
            return False
        if not self._same_mid(old_info[7] if len(old_info) > 7 else "", data.get("mid")):
            return False
        new_retweeted = self._parse_retweeted_status(data.get("转发微博"))
        old_retweeted = self._parse_retweeted_status(old_info[9] if len(old_info) > 9 else "")
        if not new_retweeted or not old_retweeted:
            return False
        if not self._same_mid(new_retweeted.get("mid"), old_retweeted.get("mid")):
            return False
        old_cover = str(old_retweeted.get("video_cover") or "")
        return not old_cover or not self._local_post_image_exists(old_cover)

    def _commit_post_image_dir(self, user_dir: Path, post_mid: str, temp_dir: Path | None) -> Path:
        """
        将临时图片目录切换为 posts/<mid>，并移除同一用户其他旧微博图片目录。

        temp_dir 为 None 时只保留当前 mid 目录；若当前 mid 目录不存在，则清空旧目录。
        """
        posts_dir = user_dir / "posts"
        posts_dir.mkdir(parents=True, exist_ok=True)
        target_dir = posts_dir / self._sanitize_path_part(post_mid)
        keep_names = {target_dir.name}
        if temp_dir is not None:
            keep_names.add(temp_dir.name)

        for child in posts_dir.iterdir():
            if child.name in keep_names:
                continue
            self._remove_path(child)

        if temp_dir is not None:
            if target_dir.exists():
                # 正文图片补偿替换目录时，保留与图片灯箱无关的视频封面和原微博媒体。
                for name in (
                    "video_cover.jpg",
                    "video_cover.thumb.jpg",
                    "video_cover_wecom.jpg",
                    "retweeted",
                ):
                    source = target_dir / name
                    destination = temp_dir / name
                    if source.exists() and not destination.exists():
                        shutil.move(str(source), str(destination))
                self._remove_path(target_dir)
            shutil.move(str(temp_dir), str(target_dir))

        return target_dir

    async def _download_image(self, url: str, save_path: Path) -> bool:
        """下载单张图片到指定路径，失败时仅记录日志；已存在则跳过。"""
        if not url:
            return False

        # 如果文件已存在，跳过下载，避免重复请求
        if save_path.exists():
            self.logger.debug("微博图片已存在，跳过下载: %s", save_path)
            return True

        saved = await self._download_post_image([url], save_path)
        if saved:
            invalidate_avatar(save_path.parent)
        return saved

    async def _download_post_image(self, candidates: list[str], save_path: Path) -> bool:
        """按候选 URL 下载一张最新微博图片，成功落盘后返回 True。"""
        urls: list[str] = []
        for item in candidates:
            for candidate in str(item).split(";"):
                self._add_pic_url(urls, candidate)
        if not urls:
            return False

        session = self.media_session()
        async with self.media.slots:
            if not await self.media.available(self._get_weibo_data_dir()):
                return False
            try:
                async with asyncio.timeout(30):
                    for candidate in urls:
                        temp = save_path.with_name(f".{save_path.name}.{uuid.uuid4().hex}.download")
                        try:
                            async with session.get(
                                candidate, headers=POST_IMAGE_HEADERS, timeout=POST_IMAGE_TIMEOUT
                            ) as resp:
                                if resp.status == 200 and await self.media.save(
                                    resp, self._get_weibo_data_dir(), temp, save_path
                                ):
                                    return True
                        except (
                            aiohttp.ClientError,
                            TimeoutError,
                            OSError,
                            ValueError,
                            Image.DecompressionBombError,
                        ) as exc:
                            self.logger.debug("图片候选下载失败 %s", type(exc).__name__)
            except TimeoutError:
                self.logger.warning("媒体下载超时，下轮补偿")
        return False

    async def _download_image_indices_to_temp(
        self,
        candidates_by_pic: list[list[str]],
        temp_dir: Path,
    ) -> list[int]:
        """下载一批微博图片到临时目录，并返回已落盘的图片序号。"""

        async def download(index, candidates):
            save_path = temp_dir / f"{index:02d}.jpg"
            if save_path.exists() and save_path.stat().st_size > 0:
                return index
            if await self._download_post_image(candidates, save_path):
                await media_io(
                    self._make_post_thumbnail, save_path, self._get_post_thumbnail_path(save_path)
                )
                return index
            return None

        saved = []
        for start in range(0, len(candidates_by_pic), 3):
            batch = candidates_by_pic[start : start + 3]
            results = await asyncio.gather(
                *(download(i, urls) for i, urls in enumerate(batch, start + 1)),
                return_exceptions=True,
            )
            saved.extend(i for i in results if isinstance(i, int))
        return saved

    async def _download_post_images_to_temp(
        self,
        candidates_by_pic: list[list[str]],
        temp_dir: Path,
        safe_username: str,
        post_mid: str,
    ) -> list[str]:
        """下载一批正文图片到临时目录，并按图片序号返回已落盘的本地 URL。"""
        saved_indices = await self._download_image_indices_to_temp(candidates_by_pic, temp_dir)
        return [
            self._build_weibo_img_url(safe_username, "posts", post_mid, f"{index:02d}.jpg")
            for index in saved_indices
        ]

    def _commit_retweeted_image_dir(
        self,
        user_dir: Path,
        post_mid: str,
        retweeted_mid: str,
        temp_dir: Path | None,
    ) -> Path:
        """将被转发微博图片临时目录切换到 posts/<mid>/retweeted/<retweeted_mid>。"""
        retweeted_root = user_dir / "posts" / self._sanitize_path_part(post_mid) / "retweeted"
        retweeted_root.mkdir(parents=True, exist_ok=True)
        target_dir = retweeted_root / self._sanitize_path_part(retweeted_mid)
        keep_names = {target_dir.name}
        if temp_dir is not None:
            keep_names.add(temp_dir.name)

        for child in retweeted_root.iterdir():
            if child.name in keep_names:
                continue
            self._remove_path(child)

        if temp_dir is not None:
            if target_dir.exists():
                # 被转发微博图片补偿时，视频封面应继续独立保留。
                for name in (
                    "video_cover.jpg",
                    "video_cover.thumb.jpg",
                    "video_cover_wecom.jpg",
                ):
                    source = target_dir / name
                    destination = temp_dir / name
                    if source.exists() and not destination.exists():
                        shutil.move(str(source), str(destination))
                self._remove_path(target_dir)
            shutil.move(str(temp_dir), str(target_dir))

        return target_dir

    async def _save_post_images(self, data: dict, keep_existing: bool = False) -> list[str]:
        """
        保存当前数据库微博对应的正文图片到 data/weibo/<用户名>/posts/<mid>/。

        先下载到临时目录，再替换当前 mid 目录；同一用户只保留数据库当前微博的图片。
        """
        username = data.get("用户名") or "unknown_user"
        safe_username = self._sanitize_username(username)
        post_mid = self._sanitize_path_part(data.get("mid") or "0")
        user_dir = self._get_weibo_data_dir() / safe_username
        candidates_by_pic = data.get("_pic_url_candidates") or []
        image_urls: list[str] = []
        existing_urls = self._parse_post_image_urls(data.get("图片"))
        existing_available_count = sum(
            1 for image_url in existing_urls if self._local_post_image_exists(image_url)
        )

        if not candidates_by_pic or post_mid == "0":
            if keep_existing:
                image_urls = existing_urls
            else:
                await media_io(self._commit_post_image_dir, user_dir, post_mid, None)
            data["图片"] = json.dumps(image_urls, ensure_ascii=False)
            return image_urls

        expected_count = len(candidates_by_pic)
        posts_dir = user_dir / "posts"
        temp_dir = posts_dir / f".{post_mid}.{uuid.uuid4().hex}.tmp"
        try:
            await media_io(temp_dir.mkdir, 0o777, True, False)
            image_urls = await self._download_post_images_to_temp(
                candidates_by_pic,
                temp_dir,
                safe_username,
                post_mid,
            )

            if len(image_urls) < expected_count:
                refreshed_candidates = await self._refresh_post_pic_url_candidates(
                    str(data.get("UID") or ""),
                    str(data.get("mid") or ""),
                )
                if refreshed_candidates:
                    expected_count = max(expected_count, len(refreshed_candidates))
                    data["_pic_url_candidates"] = refreshed_candidates
                    image_urls = await self._download_post_images_to_temp(
                        refreshed_candidates,
                        temp_dir,
                        safe_username,
                        post_mid,
                    )

            if (
                keep_existing
                and existing_urls
                and len(image_urls) <= existing_available_count
                and len(image_urls) < expected_count
            ):
                await media_io(self._remove_path, temp_dir)
                data["图片"] = json.dumps(existing_urls, ensure_ascii=False)
                self.logger.warning(
                    "%s 微博正文图片补偿下载未改善，保留已有本地图片 %s/%s 张",
                    username,
                    existing_available_count,
                    expected_count,
                )
                return existing_urls

            if image_urls:
                await media_io(self._commit_post_image_dir, user_dir, post_mid, temp_dir)
            else:
                await media_io(self._remove_path, temp_dir)
                if not keep_existing:
                    await media_io(self._commit_post_image_dir, user_dir, post_mid, None)
        except asyncio.CancelledError:
            await media_io(self._remove_path, temp_dir)
            raise
        except Exception as e:
            await media_io(self._remove_path, temp_dir)
            image_urls = existing_urls if keep_existing else []
            self.logger.warning("保存微博正文图片时发生异常（已忽略）: %s", e)

        data["图片"] = json.dumps(image_urls, ensure_ascii=False)
        return image_urls

    async def _save_retweeted_images(self, data: dict, keep_existing: bool = False) -> list[str]:
        """
        保存被转发微博图片到 data/weibo/<用户名>/posts/<mid>/retweeted/<retweeted_mid>/。

        转发内容跟随当前监控用户的最新微博目录，便于同一条微博被替换时整体清理。
        """
        retweeted = self._parse_retweeted_status(data.get("转发微博"))
        if not retweeted:
            data["转发微博"] = "{}"
            return []

        username = data.get("用户名") or "unknown_user"
        safe_username = self._sanitize_username(username)
        post_mid = self._sanitize_path_part(data.get("mid") or "0")
        retweeted_mid = self._sanitize_path_part(retweeted.get("mid") or "0")
        user_dir = self._get_weibo_data_dir() / safe_username
        candidates_by_pic = data.get("_retweeted_pic_url_candidates") or []
        existing_urls = self._parse_post_image_urls(retweeted.get("images"))
        existing_available_count = sum(
            1 for image_url in existing_urls if self._local_post_image_exists(image_url)
        )
        image_urls: list[str] = []

        if not candidates_by_pic or post_mid == "0" or retweeted_mid == "0":
            if keep_existing:
                image_urls = existing_urls
            else:
                await media_io(
                    self._commit_retweeted_image_dir, user_dir, post_mid, retweeted_mid, None
                )
            retweeted["images"] = image_urls
            data["转发微博"] = self._dump_retweeted_status(retweeted)
            return image_urls

        expected_count = len(candidates_by_pic)
        retweeted_root = user_dir / "posts" / post_mid / "retweeted"
        temp_dir = retweeted_root / f".{retweeted_mid}.{uuid.uuid4().hex}.tmp"
        try:
            await media_io(temp_dir.mkdir, 0o777, True, False)
            saved_indices = await self._download_image_indices_to_temp(candidates_by_pic, temp_dir)
            image_urls = [
                self._build_weibo_img_url(
                    safe_username,
                    "posts",
                    post_mid,
                    "retweeted",
                    retweeted_mid,
                    f"{index:02d}.jpg",
                )
                for index in saved_indices
            ]

            if len(image_urls) < expected_count:
                refreshed_candidates = await self._refresh_retweeted_pic_url_candidates(
                    str(data.get("UID") or ""),
                    str(data.get("mid") or ""),
                    str(retweeted.get("mid") or ""),
                )
                if refreshed_candidates:
                    expected_count = max(expected_count, len(refreshed_candidates))
                    data["_retweeted_pic_url_candidates"] = refreshed_candidates
                    saved_indices = await self._download_image_indices_to_temp(
                        refreshed_candidates,
                        temp_dir,
                    )
                    image_urls = [
                        self._build_weibo_img_url(
                            safe_username,
                            "posts",
                            post_mid,
                            "retweeted",
                            retweeted_mid,
                            f"{index:02d}.jpg",
                        )
                        for index in saved_indices
                    ]

            if (
                keep_existing
                and existing_urls
                and len(image_urls) <= existing_available_count
                and len(image_urls) < expected_count
            ):
                await media_io(self._remove_path, temp_dir)
                retweeted["images"] = existing_urls
                data["转发微博"] = self._dump_retweeted_status(retweeted)
                self.logger.warning(
                    "%s 被转发微博图片补偿下载未改善，保留已有本地图片 %s/%s 张",
                    username,
                    existing_available_count,
                    expected_count,
                )
                return existing_urls

            if image_urls:
                await media_io(
                    self._commit_retweeted_image_dir, user_dir, post_mid, retweeted_mid, temp_dir
                )
            else:
                await media_io(self._remove_path, temp_dir)
                if not keep_existing:
                    await media_io(
                        self._commit_retweeted_image_dir, user_dir, post_mid, retweeted_mid, None
                    )
        except asyncio.CancelledError:
            await media_io(self._remove_path, temp_dir)
            raise
        except Exception as e:
            await media_io(self._remove_path, temp_dir)
            image_urls = existing_urls if keep_existing else []
            self.logger.warning("保存被转发微博图片时发生异常（已忽略）: %s", e)

        retweeted["images"] = image_urls
        data["转发微博"] = self._dump_retweeted_status(retweeted)
        return image_urls

    async def _save_video_cover(self, data: dict, keep_existing: bool = False) -> str:
        """保存主微博视频封面，字段为空时不影响普通图片。"""
        candidates = data.get("_video_cover_url_candidates") or []
        existing_url = str(data.get("视频封面") or "").strip()
        if keep_existing and existing_url and self._local_post_image_exists(existing_url):
            existing_path = self._get_local_post_image_path(existing_url)
            if existing_path:
                thumb = self._get_post_thumbnail_path(existing_path)
                if not thumb.exists():
                    await media_io(self._make_post_thumbnail, existing_path, thumb)
            return existing_url

        post_mid = self._sanitize_path_part(data.get("mid") or "0")
        if not candidates or post_mid == "0":
            data["视频封面"] = existing_url if keep_existing else ""
            return str(data["视频封面"])

        safe_username = self._sanitize_username(data.get("用户名") or "unknown_user")
        save_path = (
            self._get_weibo_data_dir() / safe_username / "posts" / post_mid / "video_cover.jpg"
        )
        local_url = self._build_weibo_img_url(safe_username, "posts", post_mid, "video_cover.jpg")
        try:
            if await self._download_post_image(candidates, save_path):
                await media_io(
                    self._make_post_thumbnail, save_path, self._get_post_thumbnail_path(save_path)
                )
                data["视频封面"] = local_url
                return local_url
        except Exception as e:
            self.logger.warning("保存微博视频封面失败（已忽略）: %s", e)

        data["视频封面"] = existing_url if keep_existing else ""
        return str(data["视频封面"])

    async def _save_retweeted_video_cover(self, data: dict, keep_existing: bool = False) -> str:
        """保存被转发微博的视频封面。"""
        retweeted = self._parse_retweeted_status(data.get("转发微博"))
        if not retweeted:
            return ""
        candidates = data.get("_retweeted_video_cover_url_candidates") or []
        existing_url = str(retweeted.get("video_cover") or "").strip()
        if keep_existing and existing_url and self._local_post_image_exists(existing_url):
            existing_path = self._get_local_post_image_path(existing_url)
            if existing_path:
                thumb = self._get_post_thumbnail_path(existing_path)
                if not thumb.exists():
                    await media_io(self._make_post_thumbnail, existing_path, thumb)
            return existing_url

        post_mid = self._sanitize_path_part(data.get("mid") or "0")
        retweeted_mid = self._sanitize_path_part(retweeted.get("mid") or "0")
        if not candidates or post_mid == "0" or retweeted_mid == "0":
            retweeted["video_cover"] = existing_url if keep_existing else ""
            data["转发微博"] = self._dump_retweeted_status(retweeted)
            return str(retweeted["video_cover"])

        safe_username = self._sanitize_username(data.get("用户名") or "unknown_user")
        save_path = (
            self._get_weibo_data_dir()
            / safe_username
            / "posts"
            / post_mid
            / "retweeted"
            / retweeted_mid
            / "video_cover.jpg"
        )
        local_url = self._build_weibo_img_url(
            safe_username,
            "posts",
            post_mid,
            "retweeted",
            retweeted_mid,
            "video_cover.jpg",
        )
        try:
            if await self._download_post_image(candidates, save_path):
                await media_io(
                    self._make_post_thumbnail, save_path, self._get_post_thumbnail_path(save_path)
                )
                retweeted["video_cover"] = local_url
                data["转发微博"] = self._dump_retweeted_status(retweeted)
                return local_url
        except Exception as e:
            self.logger.warning("保存被转发微博视频封面失败（已忽略）: %s", e)

        retweeted["video_cover"] = existing_url if keep_existing else ""
        data["转发微博"] = self._dump_retweeted_status(retweeted)
        return str(retweeted["video_cover"])

    def _resize_cover_for_wecom(self, cover_path: Path, wecom_path: Path) -> bool:
        """
        将微博封面图 resize 为企业微信图文消息推荐尺寸 1068×455，并保存为 JPG。
        企业微信 picurl 建议：大图 1068×455，文件建议 1MB 以下。
        失败时仅记录日志，不影响主流程。
        """
        try:
            with Image.open(cover_path) as img:
                check_pixels(img)
                img = img.convert("RGB")
                # 企业微信图文消息推荐大图尺寸
                target_w, target_h = 1068, 455
                img_resized = img.resize((target_w, target_h), Image.Resampling.LANCZOS)
                wecom_path.parent.mkdir(parents=True, exist_ok=True)
                # 质量 85 通常能保证 <1MB，同时兼顾清晰度
                img_resized.save(wecom_path, "JPEG", quality=85, optimize=True)
            self.logger.debug("已生成企业微信专用封面: %s", wecom_path)
            return True
        except Exception as e:
            self.logger.debug("生成企业微信封面失败（已忽略）: %s", e)
            return False

    async def _save_user_images(self, user_info: dict) -> None:
        """
        将微博用户主页中的头像、封面图保存到 data/weibo/<用户名>/ 目录下。

        包含：profile_image_url、avatar_large、avatar_hd、cover_image_phone。

        说明：
        - 微博返回的图片链接带有 Expires 与 ssig 等参数，属于临时链接；
        - 这里在监控获取到数据、链接仍然有效时尽快下载并持久化到本地；
        - 如果链接已经过期或下载失败，只记录日志，不影响主流程。
        """
        try:
            username = user_info.get("screen_name") or "unknown_user"
            safe_username = self._sanitize_username(username)
            user_dir = self._get_weibo_data_dir() / safe_username

            profile_url = user_info.get("profile_image_url") or ""
            avatar_large_url = user_info.get("avatar_large") or ""
            avatar_hd_url = user_info.get("avatar_hd") or ""
            cover_image_phone_url = user_info.get("cover_image_phone") or ""

            # 如果都没有可用链接，直接返回
            if not any([profile_url, avatar_large_url, avatar_hd_url, cover_image_phone_url]):
                return

            # 固定文件名，便于后续引用
            tasks: list[asyncio.Task] = []

            if profile_url:
                tasks.append(
                    asyncio.create_task(
                        self._download_image(profile_url, user_dir / "profile_image.jpg")
                    )
                )
            if avatar_large_url:
                tasks.append(
                    asyncio.create_task(
                        self._download_image(avatar_large_url, user_dir / "avatar_large.jpg")
                    )
                )
            if avatar_hd_url:
                tasks.append(
                    asyncio.create_task(
                        self._download_image(avatar_hd_url, user_dir / "avatar_hd.jpg")
                    )
                )
            if cover_image_phone_url:
                tasks.append(
                    asyncio.create_task(
                        self._download_image(
                            cover_image_phone_url, user_dir / "cover_image_phone.jpg"
                        )
                    )
                )

            if tasks:
                await asyncio.gather(*tasks, return_exceptions=True)
        except Exception as e:
            # 防御性处理，避免头像下载影响监控主流程
            self.logger.warning("保存微博头像时发生异常（已忽略）: %s", e)
