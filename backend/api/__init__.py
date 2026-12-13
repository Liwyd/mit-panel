from .superadmin.routers import router as superadmin_routers
from .superadmin.monitoring import router as monitoring_routers
from .superadmin.resellers import router as superadmin_reseller_routers
from .reseller.routers import router as reseller_routers
from .admin.routers import router as admin_routers
from .public.routers import router as public_routers
from .bot.routers import router as bot_routers
from .agent.routers import router as agent_routers
from .bots.routers import router as bots_routers
from .topup_bot.routers import router as topup_bot_routers

from .bots.maintenance import router as maintenance_router

roter_list = [
    maintenance_router,
    monitoring_routers,
    superadmin_routers,
    superadmin_reseller_routers,
    reseller_routers,
    admin_routers,
    public_routers,
    bot_routers,
    agent_routers,
    bots_routers,
    topup_bot_routers,
]
