-- 盐AI 独立数据库与独立账号
-- 用法（在服务器上以 postgres 超级用户执行）：
--   sudo -u postgres psql -v app_password="'换成你的强密码'" -f deploy/scripts/create-database.sql
--
-- 隔离要求：盐AI 使用自己的库 yanai 与账号 yanai，不得复用其他业务（如小贝客服网）的库或账号。

\set ON_ERROR_STOP on

DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'yanai') THEN
    CREATE ROLE yanai LOGIN PASSWORD :'app_password';
  ELSE
    ALTER ROLE yanai WITH LOGIN PASSWORD :'app_password';
  END IF;
END
$$;

SELECT 'CREATE DATABASE yanai OWNER yanai ENCODING ''UTF8'''
WHERE NOT EXISTS (SELECT 1 FROM pg_database WHERE datname = 'yanai')\gexec

-- 只授予本库权限；不授予其他库，避免跨业务访问
REVOKE ALL ON DATABASE yanai FROM PUBLIC;
GRANT CONNECT, TEMPORARY ON DATABASE yanai TO yanai;

\connect yanai

REVOKE ALL ON SCHEMA public FROM PUBLIC;
GRANT USAGE, CREATE ON SCHEMA public TO yanai;
ALTER SCHEMA public OWNER TO yanai;

-- 迁移会以 yanai 身份建表，无需额外授权
SELECT 'database yanai ready for role yanai' AS status;
