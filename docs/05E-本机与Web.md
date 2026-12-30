# 本机包与 Web 的适用边界

[使用目录](README.md) · 本人版 1.0.50（1005002） · [证据说明](90-依据与版本.md)

本人发行清单见[交付文件](06C-版本兼容与实证.md)。本套操作说明针对该 Android 包。没有与之配对交付的浏览器客户端或跨端同步验证记录。<!--km:D0F9CCC6DEAA6-->

在对应源码中，web/__main__.py 提供配套服务入口，web/server.py 组装 HTTP 服务、WebShellController 和 StoreActor。HTTP 请求经队列把存储工作交给 WebRuntime 所在线程。web/handlers_course.py 和本机课程适配代码都使用 CourseAnswering。

这里能确认的是源码依赖关系。共享代码不说明两个入口共享同一正在运行的会话或同一份手机数据。浏览器不是本包已证实的换机、备份或续学入口。
