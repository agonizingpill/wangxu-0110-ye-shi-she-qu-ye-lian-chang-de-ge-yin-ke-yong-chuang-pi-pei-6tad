# 夜室

社区共享排练室按场地容量、夜间开放时段和真实隔音测次提供可预约窗口。管理员发布隔音特征契约，预约员绑定经独立验收的测次。系统将原生测次和经许可保守换算的测次分别标记，异常或过期数据送入复核队列。

## 本地运行

使用 Python 3.11.2，直接运行：

    python3 -m app demo
    python3 -m unittest
    python3 -m app seed
    python3 -m app call active-contract --role viewer --body '{}'
    python3 -m app call search --role viewer --body '{"day":"2026-12-18","starts":1140,"ends":1280,"group_size":6,"minimum_duration":45,"district":"South"}'

演示在临时数据库依次获取可预约结果、确认一项预留，并尝试为同一窗口重复占位。正式运行时在数据目录使用 SQLite WAL。查看 [服务命令](docs/http.md)、[隔音测次](docs/acoustics.md)、[预约流程](docs/rehearsal-window.md) 和 [规则换版与预留续留](docs/contract-switch.md)。

隔音规则换版时，管理员用 `switch-contract` 原子地激活草稿契约并批量重排所有 `held` 预留：每单按原搜索参数重跑，名额取原搜索当时返回的窗口数，用新规评估旧契约绑定的测次；重排只腾出本单窗口，其他占位按换版前计算。原窗口仍入选则续留（新快照 + 新纪元绑定，随后可按新规确认），否则释放。切换失败整体回滚，仍按旧规搜索和确认；`switch-report` 可查每批续留与释放的单号。

    python3 -m app call new-contract --role admin --body '{"name":"FC-NEW","layout":"spectral","max_age_days":21,"minimum_loss":31,"permits_basic":false}'
    python3 -m app call switch-contract --role admin --body '{"contract":"FC-NEW","previous":"FC-BASE","reference":"SW-001"}'
    python3 -m app call switch-report --role viewer --body '{"reference":"SW-001"}'

## Docker

    docker compose up -d --build --wait
    docker compose exec -T api python3 -m app seed
    curl -fsS http://127.0.0.1:18709/health
    docker compose exec -T api python3 -m unittest

HTTP 会话通过 POST /session 取得。读取开放窗口使用 viewer，登记测次和预留使用 operator，复核测次与确认预约使用 admin。各服务的健康检查、存储快照和审计见 [部署说明](docs/operating.md)。示例凭据仅用于本地演示。
