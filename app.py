cat > app.py << 'EOF'
"""
Video Hosting Platform - Complete Single File Application
TikTok-style video sharing with email OTP authentication
"""

from flask import Flask, render_template, request, jsonify, session, redirect, url_for
from flask_sqlalchemy import SQLAlchemy
from flask_login import LoginManager, UserMixin, login_user, logout_user, login_required, current_user
from flask_mail import Mail, Message
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
from werkzeug.utils import secure_filename
from datetime import datetime, timedelta
import os
import re
import random
import secrets
import subprocess
from PIL import Image

# ==================== APP CONFIGURATION ====================
app = Flask(__name__)
app.config['SECRET_KEY'] = os.environ.get('SECRET_KEY', 'dev-key-change-me')
app.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite:///video_hosting.db'
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False
app.config['UPLOAD_FOLDER'] = 'static/uploads'
app.config['MAX_CONTENT_LENGTH'] = 500 * 1024 * 1024  # 500MB
app.config['ALLOWED_EXTENSIONS'] = {'mp4', 'mov', 'webm', 'mkv'}

# Email config (Update these in .env file)
app.config['MAIL_SERVER'] = os.environ.get('MAIL_SERVER', 'smtp.gmail.com')
app.config['MAIL_PORT'] = int(os.environ.get('MAIL_PORT', 587))
app.config['MAIL_USERNAME'] = os.environ.get('MAIL_USERNAME', '')
app.config['MAIL_PASSWORD'] = os.environ.get('MAIL_PASSWORD', '')
app.config['MAIL_DEFAULT_SENDER'] = os.environ.get('MAIL_DEFAULT_SENDER', 'noreply@videohost.com')

# Initialize extensions
db = SQLAlchemy(app)
login_manager = LoginManager(app)
login_manager.login_view = 'login_page'
mail = Mail(app)
limiter = Limiter(app, key_func=get_remote_address, default_limits=["100 per hour"])

# Create upload folder
os.makedirs(app.config['UPLOAD_FOLDER'], exist_ok=True)
os.makedirs(os.path.join(app.config['UPLOAD_FOLDER'], 'thumbnails'), exist_ok=True)

# ==================== DATABASE MODELS ====================
class User(UserMixin, db.Model):
    id = db.Column(db.Integer, primary_key=True)
    email = db.Column(db.String(120), unique=True, nullable=False)
    username = db.Column(db.String(80), unique=True, nullable=False)
    password = db.Column(db.String(200))
    avatar = db.Column(db.String(200), default='default.jpg')
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    otp = db.Column(db.String(6))
    otp_expiry = db.Column(db.DateTime)
    email_verified = db.Column(db.Boolean, default=False)
    
    def set_otp(self):
        self.otp = ''.join(str(random.randint(0, 9)) for _ in range(6))
        self.otp_expiry = datetime.utcnow() + timedelta(minutes=10)
        db.session.commit()
        return self.otp
    
    def verify_otp(self, code):
        if self.otp and self.otp == code and datetime.utcnow() < self.otp_expiry:
            self.email_verified = True
            self.otp = None
            db.session.commit()
            return True
        return False

class Video(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    title = db.Column(db.String(200), nullable=False)
    filename = db.Column(db.String(300), nullable=False)
    thumbnail = db.Column(db.String(300), default='default.jpg')
    views = db.Column(db.Integer, default=0)
    likes = db.Column(db.Integer, default=0)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'))
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    user = db.relationship('User', backref='videos')
    
    @property
    def video_url(self):
        return f'/static/uploads/{self.filename}'
    
    @property
    def thumbnail_url(self):
        return f'/static/uploads/thumbnails/{self.thumbnail}' if self.thumbnail != 'default.jpg' else '/static/default-thumb.jpg'
    
    @property
    def public_url(self):
        return url_for('watch_video', video_id=self.id, _external=True)

class Like(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'))
    video_id = db.Column(db.Integer, db.ForeignKey('video.id'))
    __table_args__ = (db.UniqueConstraint('user_id', 'video_id'),)

class Comment(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    content = db.Column(db.Text, nullable=False)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'))
    video_id = db.Column(db.Integer, db.ForeignKey('video.id'))
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    user = db.relationship('User', backref='comments')

# Create tables
with app.app_context():
    db.create_all()

@login_manager.user_loader
def load_user(user_id):
    return User.query.get(int(user_id))

# ==================== HELPER FUNCTIONS ====================
def allowed_file(filename):
    return '.' in filename and filename.rsplit('.', 1)[1].lower() in app.config['ALLOWED_EXTENSIONS']

def generate_thumbnail(video_path, thumb_path):
    try:
        cmd = ['ffmpeg', '-i', video_path, '-ss', '1', '-vframes', '1', '-vf', 'scale=320:-1', '-y', thumb_path]
        subprocess.run(cmd, capture_output=True, check=True)
        return True
    except:
        return False

def send_otp_email(email, otp):
    try:
        msg = Message('VideoHost Verification Code', recipients=[email])
        msg.body = f'Your verification code is: {otp}\nValid for 10 minutes.'
        mail.send(msg)
        return True
    except:
        return False

# ==================== ROUTES ====================
@app.route('/')
def index():
    videos = Video.query.order_by(Video.created_at.desc()).limit(30).all()
    return render_template('base.html', videos=videos)

@app.route('/login')
def login_page():
    return render_template('login.html')

@app.route('/send-otp', methods=['POST'])
def send_otp():
    data = request.get_json()
    email = data.get('email')
    is_signup = data.get('is_signup', False)
    
    user = User.query.filter_by(email=email).first()
    
    if is_signup and user:
        return jsonify({'success': False, 'message': 'Email already registered'})
    if not is_signup and not user:
        return jsonify({'success': False, 'message': 'No account found'})
    
    if not user:
        username = email.split('@')[0]
        # Make username unique
        base = username
        counter = 1
        while User.query.filter_by(username=username).first():
            username = f"{base}{counter}"
            counter += 1
        user = User(email=email, username=username)
        db.session.add(user)
        db.session.commit()
    
    otp = user.set_otp()
    if send_otp_email(email, otp):
        session['temp_email'] = email
        return jsonify({'success': True})
    return jsonify({'success': False, 'message': 'Failed to send email'})

@app.route('/verify-otp', methods=['POST'])
def verify_otp():
    data = request.get_json()
    email = data.get('email')
    otp = data.get('otp')
    username = data.get('username')
    remember = data.get('remember', False)
    
    user = User.query.filter_by(email=email).first()
    if user and user.verify_otp(otp):
        if username and not user.username:
            user.username = username
            db.session.commit()
        login_user(user, remember=remember)
        session.pop('temp_email', None)
        return jsonify({'success': True})
    return jsonify({'success': False, 'message': 'Invalid OTP'})

@app.route('/logout')
@login_required
def logout():
    logout_user()
    return jsonify({'success': True})

@app.route('/dashboard')
@login_required
def dashboard():
    return render_template('dashboard.html')

@app.route('/upload', methods=['POST'])
@login_required
def upload_video():
    if 'video' not in request.files:
        return jsonify({'success': False, 'message': 'No file'})
    
    file = request.files['video']
    if file.filename == '':
        return jsonify({'success': False, 'message': 'No file selected'})
    
    if not allowed_file(file.filename):
        return jsonify({'success': False, 'message': 'File type not allowed'})
    
    # Save video
    ext = file.filename.rsplit('.', 1)[1].lower()
    filename = f"{secrets.token_hex(8)}_{datetime.now().timestamp()}.{ext}"
    video_path = os.path.join(app.config['UPLOAD_FOLDER'], filename)
    file.save(video_path)
    
    # Generate thumbnail
    thumb_filename = f"thumb_{filename}.jpg"
    thumb_path = os.path.join(app.config['UPLOAD_FOLDER'], 'thumbnails', thumb_filename)
    generate_thumbnail(video_path, thumb_path)
    
    title = request.form.get('title', filename.rsplit('.', 1)[0])
    
    video = Video(
        title=title,
        filename=filename,
        thumbnail=thumb_filename if os.path.exists(thumb_path) else 'default.jpg',
        user_id=current_user.id
    )
    db.session.add(video)
    db.session.commit()
    
    return jsonify({'success': True, 'video': {'id': video.id, 'title': video.title, 'thumbnail': video.thumbnail_url, 'views': video.views, 'likes': video.likes}})

@app.route('/my-videos')
@login_required
def my_videos():
    videos = Video.query.filter_by(user_id=current_user.id).order_by(Video.created_at.desc()).all()
    return jsonify([{'id': v.id, 'title': v.title, 'thumbnail': v.thumbnail_url, 'views': v.views, 'likes': v.likes, 'public_url': v.public_url} for v in videos])

@app.route('/video/<int:video_id>')
def watch_video(video_id):
    video = Video.query.get_or_404(video_id)
    video.views += 1
    db.session.commit()
    return render_template('watch.html', video=video)

@app.route('/api/video/<int:video_id>/like', methods=['POST'])
@login_required
def like_video(video_id):
    existing = Like.query.filter_by(user_id=current_user.id, video_id=video_id).first()
    video = Video.query.get(video_id)
    
    if existing:
        db.session.delete(existing)
        video.likes -= 1
        liked = False
    else:
        like = Like(user_id=current_user.id, video_id=video_id)
        db.session.add(like)
        video.likes += 1
        liked = True
    
    db.session.commit()
    return jsonify({'liked': liked, 'count': video.likes})

@app.route('/api/video/<int:video_id>/comment', methods=['POST'])
@login_required
def add_comment(video_id):
    data = request.get_json()
    content = data.get('content', '').strip()
    if not content:
        return jsonify({'success': False, 'message': 'Comment cannot be empty'})
    
    comment = Comment(content=content, user_id=current_user.id, video_id=video_id)
    db.session.add(comment)
    db.session.commit()
    
    return jsonify({'success': True, 'comment': {'content': content, 'username': current_user.username, 'created_at': datetime.now().isoformat()}})

@app.route('/api/video/<int:video_id>/comments')
def get_comments(video_id):
    comments = Comment.query.filter_by(video_id=video_id).order_by(Comment.created_at.desc()).limit(50).all()
    return jsonify([{'content': c.content, 'username': c.user.username, 'created_at': c.created_at.isoformat()} for c in comments])

@app.route('/api/video/<int:video_id>', methods=['DELETE'])
@login_required
def delete_video(video_id):
    video = Video.query.get_or_404(video_id)
    if video.user_id != current_user.id:
        return jsonify({'success': False, 'message': 'Unauthorized'})
    
    # Delete files
    video_path = os.path.join(app.config['UPLOAD_FOLDER'], video.filename)
    thumb_path = os.path.join(app.config['UPLOAD_FOLDER'], 'thumbnails', video.thumbnail)
    if os.path.exists(video_path): os.remove(video_path)
    if os.path.exists(thumb_path): os.remove(thumb_path)
    
    db.session.delete(video)
    db.session.commit()
    return jsonify({'success': True})

@app.route('/api/search')
def search():
    q = request.args.get('q', '')
    if not q:
        return jsonify([])
    videos = Video.query.filter(Video.title.contains(q)).order_by(Video.created_at.desc()).limit(30).all()
    return jsonify([{'id': v.id, 'title': v.title, 'thumbnail': v.thumbnail_url, 'views': v.views} for v in videos])

if __name__ == '__main__':
    print("\n" + "="*50)
    print("🎬 Video Hosting Platform Started!")
    print("="*50)
    print(f"📍 Local URL: http://localhost:5000")
    print(f"📱 Dashboard: http://localhost:5000/dashboard")
    print(f"🔐 Login: http://localhost:5000/login")
    print("\n📌 For Public Sharing (Ngrok):")
    print("   ngrok http 5000")
    print("="*50 + "\n")
    app.run(host='0.0.0.0', port=5000, debug=True)
EOF