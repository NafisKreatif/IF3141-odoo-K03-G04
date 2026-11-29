from odoo.tests.common import TransactionCase

from odoo.addons.cloudlaundry.models.master_data import PERAN_KE_GRUP


class TestPeranGrup(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.group_user = cls.env.ref("base.group_user")
        cls.grup_cloudlaundry = cls.env["res.groups"].browse(
            [cls.env.ref(x).id for x in PERAN_KE_GRUP.values()]
        )

    def _buat_user(self, login, **extra):
        return self.env["res.users"].create(
            {
                "name": login,
                "login": login,
                "groups_id": [(6, 0, [self.group_user.id])],
                **extra,
            }
        )

    def _grup_cloudlaundry(self, user):
        return user.groups_id & self.grup_cloudlaundry

    def test_create_dengan_peran_kurir(self):
        user = self._buat_user("cl_kurir", x_peran="kurir")
        kurir = self.env.ref("cloudlaundry.group_cloudlaundry_kurir")
        self.assertEqual(self._grup_cloudlaundry(user), kurir)

    def test_ubah_peran_ke_admin(self):
        user = self._buat_user("cl_ubah", x_peran="kurir")
        user.write({"x_peran": "admin"})
        admin = self.env.ref("cloudlaundry.group_cloudlaundry_admin")
        self.assertEqual(self._grup_cloudlaundry(user), admin)
        self.assertNotIn(
            self.env.ref("cloudlaundry.group_cloudlaundry_kurir"), user.groups_id
        )
        self.assertIn(self.group_user, user.groups_id)

    def test_kosongkan_peran(self):
        user = self._buat_user("cl_kosong", x_peran="finance")
        user.write({"x_peran": False})
        self.assertFalse(self._grup_cloudlaundry(user))
        self.assertIn(self.group_user, user.groups_id)
