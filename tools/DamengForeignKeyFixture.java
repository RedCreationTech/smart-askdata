// 达梦本地验收库的唯一命名外键样本，仅供显式调用，账号和密码来自环境变量。
import java.sql.*;

class DamengForeignKeyFixture {
    public static void main(String[] args) throws Exception {
        if (args.length != 1 || !args[0].matches("[a-f0-9]{8}"))
            throw new IllegalArgumentException("需要八位十六进制验收编号");
        String parent = "zz_fkp_" + args[0];
        String child = "zz_fkc_" + args[0];
        Class.forName("dm.jdbc.driver.DmDriver");
        String url = "jdbc:dm://127.0.0.1:" + System.getenv().getOrDefault("ZZ_DM_PORT", "15236") + "?schema=SYSDBA";
        try (Connection conn = DriverManager.getConnection(url, "SYSDBA",
                System.getenv().getOrDefault("ZZ_PASSWORD", "zztest1234")); Statement s = conn.createStatement()) {
            s.execute("CREATE TABLE \"" + parent + "\" (\"id\" INT PRIMARY KEY)");
            s.execute("CREATE TABLE \"" + child + "\" (\"id\" INT PRIMARY KEY, \"parent_id\" INT, "
                + "CONSTRAINT \"fk_" + args[0] + "\" FOREIGN KEY (\"parent_id\") REFERENCES \"" + parent + "\" (\"id\"))");
            s.execute("COMMENT ON TABLE \"" + child + "\" IS '外键验收子表'");
            s.execute("COMMENT ON COLUMN \"" + child + "\".\"parent_id\" IS '指向父记录'");
            s.execute("GRANT SELECT ON \"SYSDBA\".\"" + parent + "\" TO \"askdata_ro\"");
            s.execute("GRANT SELECT ON \"SYSDBA\".\"" + child + "\" TO \"askdata_ro\"");
            System.out.println("created " + parent + " " + child);
        }
    }
}
