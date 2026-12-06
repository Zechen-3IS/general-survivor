const api = require('../../services/api/index');

Page({
  data: {
    sections: []
  },
  onLoad() {
    api.getRulesSummary().then((res) => {
      this.setData({ sections: res.data });
    });
  }
});
