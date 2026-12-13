"""
角色与权限.

重点: 权限在数据层生效, 不是靠提示词。
用户看不到的数据, 根本不会进入模型的上下文。
"""

from dataclasses import dataclass, field

ALL_COUNTRIES = ["DE", "FR", "NL", "PL", "UK"]


@dataclass(frozen=True)
class User:
    user_id: str
    display_name: str
    role: str
    countries: tuple           # 能看哪些国家
    can_see_cost: bool         # 能否看成本和毛利
    can_propose_changes: bool
    can_approve_changes: bool

    def allows(self, country: str) -> bool:
        return country in self.countries

    def scope_label(self) -> str:
        return ", ".join(self.countries)


def _user(uid, name, role, countries, cost, propose, approve):
    return User(uid, name, role, tuple(countries), cost, propose, approve)


# 演示用的固定用户表。真实系统里应该接公司的 SSO / IAM。
USERS = {
    "analyst_de": _user(
        "analyst_de", "Anna (Pricing analyst DE)", "country_analyst",
        ["DE"], True, True, False),
    "analyst_fr": _user(
        "analyst_fr", "Bruno (Pricing analyst FR)", "country_analyst",
        ["FR"], True, True, False),
    "manager_eu": _user(
        "manager_eu", "Carla (Pricing manager EU)", "pricing_manager",
        ALL_COUNTRIES, True, True, True),
    "sales_de": _user(
        "sales_de", "Dirk (Sales DE)", "sales",
        ["DE"], False, False, False),
}

DEFAULT_USER = "analyst_de"


def get_user(user_id: str) -> User:
    return USERS.get(user_id, USERS[DEFAULT_USER])


def resolve_countries(user: User, requested: str | None) -> tuple[list[str], str | None]:
    """
    把用户要求的国家和权限求交集。
    返回 (允许的国家列表, 被拒绝的说明)。
    """
    if requested is None:
        return list(user.countries), None
    requested = requested.upper()
    if requested not in ALL_COUNTRIES:
        return list(user.countries), f"不认识国家代码 {requested}。"
    if not user.allows(requested):
        return [], (f"你的角色只能看 {user.scope_label()} 的数据，"
                    f"不包括 {requested}。")
    return [requested], None
