/**
 * F5：默认走本地 API。连不上时可改 useMock: true。
 * 开发者工具里若 127.0.0.1 不通，可改成 localhost 或电脑局域网 IP。
 */
module.exports = {
  useMock: false,
  // 头像走后端 /static；用 127.0.0.1 比 localhost 更稳
  apiBase: 'http://127.0.0.1:8001',
  appName: '签表幸存者',
  edition: '旧纳版',
  // 开发态固定登录该模拟账号（不可在端内切换其他用户）
  defaultUserNickname: '旧纳21'
};
