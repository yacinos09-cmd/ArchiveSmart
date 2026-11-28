import pytest

from archivision.services.admin_service import AdminService
from archivision.services.auth_service import AuthError, change_password, login, reset_admin_with_recovery
from archivision.services.authorization import PermissionDenied, require


def role_id(con, name):
    return con.execute("SELECT id FROM roles WHERE name=?", (name,)).fetchone()[0]


def test_admin_has_everything(admin):
    assert admin.is_admin and admin.can("users.manage")


def test_wrong_password_and_lockout(con, admin):
    for _ in range(5):
        with pytest.raises(AuthError):
            login(con, "admin", "mauvais-mot")
    with pytest.raises(AuthError, match="verrouillé"):
        login(con, "admin", "Archives2026!")
    # 16 minutes plus tard, le compte est de nouveau utilisable
    import time
    assert login(con, "admin", "Archives2026!", now=time.time() + 16 * 60).is_admin


def test_roles_and_permissions(con, admin):
    adm = AdminService(con, admin)
    uid = adm.create_user("lea", "Consult123", role_id(con, "Consultant"))
    s = login(con, "lea", "Consult123")
    assert s.must_change_pw
    assert s.can("search.use") and not s.can("export.clip")
    with pytest.raises(PermissionDenied):
        require(s, "export.clip")
    # l'admin ajuste le rôle : les consultants peuvent désormais exporter
    rid = role_id(con, "Consultant")
    adm.update_role(rid, permissions=adm.role_permissions(rid) | {"export.clip"})
    assert login(con, "lea", "Consult123").can("export.clip")
    change_password(con, s, "Consult123", "Nouveau456")
    assert not login(con, "lea", "Nouveau456").must_change_pw
    with pytest.raises(PermissionDenied):
        AdminService(con, s).list_users()
    adm.update_user(uid, active=False)
    with pytest.raises(AuthError, match="désactivé"):
        login(con, "lea", "Nouveau456")


def test_last_admin_protected(con, admin):
    adm = AdminService(con, admin)
    with pytest.raises(AuthError, match="administrateur"):
        adm.update_user(admin.user_id, role_id=role_id(con, "Archiviste"))
    with pytest.raises(AuthError):
        adm.delete_role(role_id(con, "Administrateur"))


def test_recovery_code(con):
    from archivision.services.auth_service import create_first_admin
    code = create_first_admin(con, "chef", "Archives2026!")
    reset_admin_with_recovery(con, code.lower(), "chef", "Nouveau2027!")
    assert login(con, "chef", "Nouveau2027!").is_admin
    with pytest.raises(AuthError):
        reset_admin_with_recovery(con, "AAAA-BBBB-CCCC-DDDD", "chef", "Autre2028!!")


def test_audit_written(con, admin):
    rows = AdminService(con, admin).audit_entries()
    assert any(r["action"] == "login.ok" for r in rows)
