from .models import WeiboSnapshot

INSERT_SQL = (
    "INSERT INTO weibo (UID, 用户名, 认证信息, 简介, 粉丝数, 微博数, 文本, mid, "
    "图片, 转发微博, 正文结构, 标签, 内容类型, 视频封面, published_at) "
    "VALUES (%(UID)s, %(用户名)s, %(认证信息)s, %(简介)s, %(粉丝数)s, "
    "%(微博数)s, %(文本)s, %(mid)s, %(图片)s, %(转发微博)s, %(正文结构)s, "
    "%(标签)s, %(内容类型)s, %(视频封面)s, %(published_at)s)"
)
UPDATE_SQL = (
    "UPDATE weibo SET 用户名=%(用户名)s, 认证信息=%(认证信息)s, 简介=%(简介)s, "
    "粉丝数=%(粉丝数)s, 微博数=%(微博数)s, 文本=%(文本)s, mid=%(mid)s, "
    "图片=%(图片)s, 转发微博=%(转发微博)s, 正文结构=%(正文结构)s, "
    "标签=%(标签)s, 内容类型=%(内容类型)s, 视频封面=%(视频封面)s, published_at=%(published_at)s "
    "WHERE UID=%(UID)s"
)


class WeiboRepository:
    async def load_old_info(self):
        """从数据库加载旧信息"""
        try:
            sql = (
                "SELECT UID, NULL, NULL, NULL, NULL, 微博数, 文本, mid, 图片, "
                "转发微博, 正文结构, 标签, 内容类型, 视频封面 FROM weibo"
            )
            results = await self.read_targets(sql, "UID", self.weibo_config.uids)
            self.old_data_dict = {row[0]: WeiboSnapshot(*row) for row in results}
            # 检查是否是首次创建数据库（表为空）
            self._is_first_time = not results and not await self.db.execute_query(
                "SELECT 1 FROM weibo LIMIT 1"
            )
        except Exception as e:
            self.logger.error(f"加载旧数据失败: {e}")
            raise

    def _data_to_old_info_tuple(self, data: dict) -> tuple:
        """将当前微博数据转换为 old_data_dict 使用的行结构。"""
        return WeiboSnapshot(
            data["UID"],
            data["用户名"],
            data["认证信息"],
            data["简介"],
            data["粉丝数"],
            data["微博数"],
            data["文本"],
            data["mid"],
            data["图片"],
            data["转发微博"],
            data["正文结构"],
            data["标签"],
            data["内容类型"],
            data["视频封面"],
        )
