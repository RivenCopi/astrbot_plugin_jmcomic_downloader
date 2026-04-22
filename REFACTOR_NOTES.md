# JMComic 插件重构说明

**重构版本：** v2.0（2024 年）  
**重构内容：** 配置精简、代码优化、功能增强  
**向后兼容性：** ⚠️ 配置键已更改，需要重新配置

## 🔄 从旧版升级

### 配置键映射表

| 旧配置键 | 新配置键 | 说明 |
|---------|---------|------|
| `max_images_per_album` | `download.max_images` | 最多下载图片数 |
| `batch_size_images` | `send.merge_size` | 合并转发大小 |
| `enable_zip_download` | `compress.enable_zip` | 是否生成 zip |
| *(新增)* | `compress.encrypt` | 是否加密 zip |
| *(新增)* | `compress.password` | 压缩包密码 |
| *(新增)* | `cache.enable_cache` | 是否启用缓存 |

### 升级步骤

1. **备份旧配置**
   ```
   # 在 WebUI 或配置文件中保存旧的配置值
   ```

2. **清空缓存**（可选，但推荐）
   ```powershell
   # 删除旧缓存以避免冲突
   Remove-Item "path\to\astrbot\data\plugin_data\jmcomic_downloader\*" -Recurse
   ```

3. **重新加载插件**
   - 在 AstrBot WebUI 中找到该插件
   - 点击"重新加载"或"更新配置"
   - 根据新配置 schema 重新设置各项

## ✨ 新功能亮点

### 1. 多章节下载支持
```
/jm 350234 p1-p5      # 下载第 1~5 章
/jm 350234 p1 p2 p3   # 下载第 1、2、3 章
```

### 2. 加密压缩包
- 自动生成 AES-256 加密的 zip 文件
- 密码可在配置中自定义（默认 114514）
- 依赖 pyzipper，未安装时降级为普通 zip

### 3. 本地缓存
- 按 `JMxxxxxx/ChapterN` 组织缓存
- 支持缓存过期时间设置（默认 7 天）
- 可在配置中禁用缓存

### 4. 更灵活的配置
- 新增 `client` 选项：选择 jmcomic 的 HTTP 客户端实现
- 新增 `timeout` 选项：网络超时时间
- 新增 `retry_count` / `retry_delay`：发送失败重试策略
- 新增 `debug` 选项：启用详细日志

## 🧪 快速测试清单

在 AstrBot 环境中部署后，按以下顺序测试：

### 基础测试
- [ ] `/jm 测试123` - 混合文本提取
- [ ] `/jm 350234` - 整本下载
- [ ] 检查合并转发是否正常
- [ ] 检查 zip 文件是否生成
- [ ] 尝试解压 zip（密码：114514）

### 章节测试
- [ ] `/jm 350234 p1` - 单章下载
- [ ] `/jm 350234 p1-p3` - 范围下载
- [ ] `/jm 350234 p1 p3` - 多选下载

### 缓存测试
- [ ] 第一次下载同一部漫画（记录时间）
- [ ] 第二次下载同一部漫画（应该快很多）
- [ ] 删除缓存后重新下载

### 配置测试
- [ ] 修改 `compress.password`，重新下载检查 zip 密码
- [ ] 禁用 `compress.enable_zip`，检查是否不生成 zip
- [ ] 修改 `send.merge_size`，检查合并转发大小

### 错误处理测试
- [ ] 输入无效的漫画 ID
- [ ] 输入超过 `max_chapters` 的章节数
- [ ] 网络断开时的重试行为

## 📋 已知问题 & 解决方案

### 问题 1：pyzipper 未安装
**症状：** zip 文件无法加密  
**解决：** 
```powershell
pip install pyzipper
```

### 问题 2：jmcomic 版本过旧
**症状：** 无法创建 option 对象  
**解决：**
```powershell
pip install -U jmcomic
```

### 问题 3：缓存混乱导致图片重复
**症状：** 同一部漫画出现重复图片  
**解决：** 
```powershell
# 删除特定漫画的缓存
Remove-Item "data/JM{album_id}" -Recurse
```

### 问题 4：腾讯风控（TencentOS）
**症状：** 提示"风控异常"或下载中断  
**解决：** 
- 等待几分钟后重试
- 尝试修改 `download.client` 为 "html"
- 配置代理或更换 IP

## 🛠️ 故障排查步骤

### 1. 检查日志
```
# 在 AstrBot WebUI Console 中查看实时日志
# 或查看本地日志文件：logs/astrbot.log
```

### 2. 启用调试模式
```
# 在插件配置中设置 debug: true
# 重新加载插件，查看详细日志
```

### 3. 验证依赖
```powershell
# 检查关键库是否安装
python -c "import jmcomic; print(f'jmcomic: {jmcomic.__version__}')"
python -c "import pyzipper; print('pyzipper: OK')"
python -c "import aiofiles; print('aiofiles: OK')"
```

### 4. 测试 jmcomic 直接调用
```python
import jmcomic
# 尝试直接下载一部漫画来测试 jmcomic 本身是否工作
jmcomic.download_album(350234)
```

## 📞 技术参考

### jmcomic 选项相关
- 官方仓库：https://github.com/hect0x7/JMComic-Crawler-Python
- option 配置文件示例：见 jmcomic 文档
- 常见配置：代理、客户端实现、并发数等

### AstrBot 相关
- 官方文档：https://docs.astrbot.app
- 插件开发指南：https://docs.astrbot.app/dev/star/plugin-new.html
- 消息组件：使用 `astrbot.api.message_components`

## 🎯 后续改进方向

1. **Web 管理界面** - 实现 WebUI 来管理缓存、查看下载历史
2. **下载队列** - 支持多个漫画同时下载，避免阻塞
3. **用户黑名单** - 实现每用户的下载配额限制
4. **OCR 支持** - 自动识别图片中的漫画 ID
5. **通知系统** - 大文件下载完成时发送通知

---

**重构作者：** AI Assistant  
**重构日期：** 2024 年  
**许可证：** 同原插件
